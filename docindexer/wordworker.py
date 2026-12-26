# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Word documents to PDF for the preview, with a Word that stays open between one document and the next.

Why: at its first export every new Word asks the default printer for its features. When that printer does not
answer (switched off, or on another network) this takes about 50 seconds; the exports after it take one or two.
Opening a new Word for each document paid that wait every time.

The Word used here lives in a separate process, on a Windows desktop of its own that is never shown:
- none of its windows can appear in front of the user;
- the documents the user opens never land in it (on the same desktop Windows hands them to a Word already
  running, even a hidden one), so closing it cannot lose anybody's work;
- it is closed together with DocIndexer, even if DocIndexer is killed (Windows job object).

Protocol (pickle on stdin/stdout): in {"src", "out"} or {"warm": True}; out ("ok",) or ("err", message).
Start: python -m docindexer.wordworker   (compiled program: DocIndexer.exe --word-worker)
"""
from __future__ import annotations

import os
import pickle
import queue
import subprocess
import sys
import threading
import time

ARG = "--word-worker"
TIMEOUT = 150           # seconds for one document, the wait for the printer included
IDLE = 600              # seconds without previews after which Word is closed


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, ARG]
    return [sys.executable, "-m", "docindexer.wordworker"]


# ===================================================================== worker
class _Word:
    def __init__(self):
        import win32con
        import win32service

        self.desktop = win32service.CreateDesktop(f"DocIndexer_word_{os.getpid()}", 0, win32con.GENERIC_ALL, None)
        self.desktop.SetThreadDesktop()         # before COM: Word opens on the desktop of who asks for it
        import pythoncom                        # only now: importing it starts COM, which makes a window here

        pythoncom.CoInitialize()
        self.app = None
        self.job = None

    def start(self):
        import win32com.client

        app = win32com.client.DispatchEx("Word.Application")
        self.app = app
        app.Visible = False
        app.DisplayAlerts = 0
        app.AutomationSecurity = 3              # macros of the documents never run
        self._tie()

    def _tie(self):
        """Word is not a child of this process: a job object closes it when this process ends in any way."""
        import win32api
        import win32con
        import win32gui
        import win32job
        import win32process

        pids = {win32process.GetWindowThreadProcessId(h)[1] for h in self.desktop.EnumDesktopWindows()
                if win32gui.GetClassName(h) == "OpusApp"}
        if self.job is None:
            self.job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
        for pid in pids:                        # only windows of this desktop: never the user's Word
            try:
                h = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
                win32job.AssignProcessToJobObject(self.job, h)
            except win32api.error:
                pass

    def alive(self) -> bool:
        try:
            return self.app is not None and bool(self.app.Version)
        except Exception:  # noqa: BLE001
            self.app = None
            return False

    def export(self, src: str | None, out: str):
        if not self.alive():
            self.start()
        if src is None:
            doc = self.app.Documents.Add(Visible=False)
        else:
            # a password is always given: a protected document fails at once instead of asking for it
            doc = self.app.Documents.Open(src, ReadOnly=True, AddToRecentFiles=False, ConfirmConversions=False,
                                          Visible=False, PasswordDocument="?")
        try:
            doc.ExportAsFixedFormat(OutputFileName=out, ExportFormat=17)        # 17 = PDF
        finally:
            doc.Close(SaveChanges=False)

    def quit(self):
        try:
            if self.app is not None:
                self.app.Quit(SaveChanges=False)
        except Exception:  # noqa: BLE001
            pass
        self.app = None


def main() -> None:
    # a thread of its own: Windows does not let the main one, which already has windows, change desktop
    t = threading.Thread(target=_loop, name="word")
    t.start()
    t.join()


def _loop() -> None:
    import tempfile

    out, inp = sys.stdout.buffer, sys.stdin.buffer
    sys.stdout = open(os.devnull, "w")          # no library may write in the channel of the answers
    word = None
    while True:
        try:
            job = pickle.load(inp)
        except (EOFError, OSError, pickle.UnpicklingError, ValueError):
            break
        try:
            if word is None:
                word = _Word()
            if job.get("warm"):
                tmp = os.path.join(tempfile.gettempdir(), f"DocIndexer_word_{os.getpid()}.pdf")
                try:
                    word.export(None, tmp)
                finally:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
            else:
                word.export(job["src"], job["out"])
            msg = ("ok",)
        except Exception as exc:  # noqa: BLE001
            info = getattr(exc, "excepinfo", None)      # COM error: Word's own words
            text = str(info[2]) if info and info[2] else f"{type(exc).__name__}: {exc}"
            msg = ("err", " ".join(text.split())[:200])
        try:
            pickle.dump(msg, out)
            out.flush()
        except OSError:
            break
    if word is not None:
        word.quit()


# =============================================================== program side
class WordServer:
    """Program side of the worker: one request at a time."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._answers: queue.Queue = queue.Queue()
        self._warming = False
        self._used = 0.0
        self._closed = False

    def _start(self):
        from .config import BASE_DIR
        from .extractworker import _kill_with_me

        self._proc = proc = subprocess.Popen(
            command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=str(BASE_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _kill_with_me(proc)
        self._answers = answers = queue.Queue()

        def read():
            while True:
                try:
                    answers.put(pickle.load(proc.stdout))
                except Exception:  # noqa: BLE001  the process is gone
                    answers.put(None)
                    return

        threading.Thread(target=read, daemon=True, name="word-answers").start()
        threading.Thread(target=self._watch_idle, args=(proc,), daemon=True, name="word-idle").start()

    def _watch_idle(self, proc):
        while proc.poll() is None:
            time.sleep(5)
            if time.monotonic() - self._used > IDLE and self._lock.acquire(blocking=False):
                try:
                    if self._proc is proc and time.monotonic() - self._used > IDLE:
                        self._stop()
                        return
                finally:
                    self._lock.release()

    def _stop(self, kill: bool = False):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if kill:
                import psutil

                try:                        # compiled program: the worker is a child of its launcher
                    for p in psutil.Process(proc.pid).children(recursive=True):
                        p.kill()
                except psutil.Error:
                    pass
                proc.kill()
            proc.stdin.close()              # the worker closes Word and ends
        except OSError:
            pass

    def _ask(self, job: dict):
        if self._closed:
            raise RuntimeError("closed")
        self._used = time.monotonic()
        if self._proc is None or self._proc.poll() is not None:
            self._start()
        try:
            pickle.dump(job, self._proc.stdin)
            self._proc.stdin.flush()
            msg = self._answers.get(timeout=TIMEOUT)
        except queue.Empty:
            self._stop(kill=True)           # its job object closes Word too
            raise TimeoutError(f"Word: {TIMEOUT} s") from None
        except OSError:
            msg = None
        self._used = time.monotonic()
        if msg is None:
            self._stop(kill=True)
            raise RuntimeError("Word: the conversion process has ended")
        if msg[0] != "ok":
            raise RuntimeError(msg[1])

    def convert(self, src: str, out: str, wanted=lambda: True) -> bool:
        """False: nobody wants the document any more, nothing was done."""
        with self._lock:
            if not wanted():
                return False
            self._ask({"src": src, "out": out})
            return True

    def warm(self):
        """Word opened in the background, the printer already asked: the first preview does not wait."""
        if self._warming or self._closed or (self._proc is not None and self._proc.poll() is None):
            return
        self._warming = True

        def work():
            try:
                with self._lock:
                    if self._proc is None or self._proc.poll() is not None:
                        self._ask({"warm": True})
            except Exception:  # noqa: BLE001  no Word on this computer: the preview will say so
                pass
            finally:
                self._warming = False

        threading.Thread(target=work, daemon=True, name="word-warm").start()

    def close(self):
        """At exit, also in the middle of a conversion."""
        self._closed = True
        self._stop(kill=self._lock.locked())


server = WordServer()


if __name__ == "__main__":
    main()
