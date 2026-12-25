# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Letture e scritture del database chieste dalla finestra, fatte in altri thread: la finestra non aspetta mai.

Letture: ogni "corsia" (lane) ha il suo thread e tiene solo l'ultima richiesta; se ne arriva una nuova, la
risposta di quella vecchia si scarta. Scritture: un solo thread, una dopo l'altra nell'ordine in cui sono state
chieste. Una lettura parte solo dopo le scritture chieste prima di lei, quindi le vede sempre.
Le risposte arrivano nel thread della finestra (deliver, chiamato da un after di Tk)."""
from __future__ import annotations

import queue
import sys
import threading
import time

IDLE = 5.0            # secondi senza richieste dopo i quali un thread chiude la sua connessione e finisce
POLL_MS = 10


class DbWork:
    def __init__(self, db, app):
        self.db, self.app = db, app
        self._cv = threading.Condition()
        self._lanes: dict = {}
        self._writes: list = []
        self._asked = self._written = 0     # scritture chieste / finite
        self._writer = False                # il thread delle scritture è acceso
        self._n = 0
        self._closed = False
        self._out: queue.SimpleQueue = queue.SimpleQueue()
        self._waiting = 0                   # risposte attese
        self._polling = False

    # ------------------------------------------------- richieste (thread della finestra)
    def read(self, lane, fn, done, owner=None, error=None, skip_busy: bool = False) -> bool:
        """fn(db) nel thread della corsia, poi done(risultato) nella finestra. owner: se quel widget nel
        frattempo è stato distrutto la risposta si scarta. skip_busy: se la corsia sta già lavorando non si
        aggiunge niente (aggiornamenti periodici)."""
        with self._cv:
            if self._closed:
                return False
            s = self._lanes.setdefault(lane, {"job": None, "last": 0, "alive": False, "busy": False})
            if skip_busy and (s["busy"] or s["job"]):
                return False
            self._n += 1
            s["last"] = self._n
            if s["job"] is None:
                self._waiting += 1          # altrimenti prende il posto della richiesta che aspettava
            s["job"] = (self._n, self._asked, fn, done, owner, error)
            if not s["alive"]:
                s["alive"] = True
                threading.Thread(target=self._read_loop, args=(lane, s), daemon=True, name=f"db-{lane}").start()
            self._cv.notify_all()
        self._poll()
        return True

    def cancel(self, lane) -> None:
        """La risposta ancora attesa di quella corsia non serve più."""
        with self._cv:
            s = self._lanes.get(lane)
            if s:
                self._n += 1
                s["last"] = self._n
                if s["job"]:
                    s["job"] = None
                    self._waiting -= 1

    def write(self, fn, done=None) -> None:
        """fn(db) nel thread delle scritture, in ordine, poi done(risultato) nella finestra."""
        with self._cv:
            closed = self._closed
            if not closed:
                self._asked += 1
                self._waiting += 1
                self._writes.append((fn, done))
                if not self._writer:
                    self._writer = True
                    # non daemon: una nota appena scritta si salva anche se il programma si sta chiudendo
                    threading.Thread(target=self._write_loop, name="db-write").start()
                self._cv.notify_all()
        if closed:
            fn(self.db)                     # programma in chiusura: si scrive subito
        else:
            self._poll()

    def stop(self, timeout: float = 15.0) -> None:
        """Prima di chiudere o sostituire il database: finisce le scritture, scarta le letture e chiude le
        connessioni di questi thread."""
        with self._cv:
            self._closed = True
            for s in self._lanes.values():
                s["job"] = None
            self._cv.notify_all()
            self._cv.wait_for(lambda: not self._writer and not any(s["alive"] for s in self._lanes.values()), timeout)

    # -------------------------------------------------------------------- thread
    def _read_loop(self, lane, s) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: s["job"] or self._closed, IDLE)
                if not s["job"]:
                    self._close_conn()
                    del self._lanes[lane]
                    s["alive"] = False
                    self._cv.notify_all()
                    return
                job, s["job"], s["busy"] = s["job"], None, True
                n, after, fn, done, owner, error = job
                self._cv.wait_for(lambda: self._written >= after or self._closed)
            res = exc = None
            try:
                if s["last"] == n and not self._closed:
                    res = fn(self.db)
            except Exception as e:  # noqa: BLE001
                exc = e
            with self._cv:
                s["busy"] = False
            self._out.put((s, n, done, owner, error, res, exc))

    def _write_loop(self) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._writes or self._closed, IDLE)
                if not self._writes:
                    self._close_conn()
                    self._writer = False
                    self._cv.notify_all()
                    return
                fn, done = self._writes.pop(0)
            res = exc = None
            try:
                res = fn(self.db)
            except Exception as e:  # noqa: BLE001
                exc = e
            with self._cv:
                self._written += 1
                self._cv.notify_all()
            self._out.put((None, 0, done, None, None, res, exc))

    def _close_conn(self) -> None:
        try:
            self.db.close()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------- risposte (thread della finestra)
    def _poll(self) -> None:
        if not self._polling:
            self._polling = True
            self.app.after(POLL_MS, self.deliver)

    def deliver(self) -> None:
        self._polling = False
        end = time.monotonic() + 0.03           # molte risposte insieme: un po' per volta
        while time.monotonic() < end:
            try:
                s, n, done, owner, error, res, exc = self._out.get_nowait()
            except queue.Empty:
                break
            with self._cv:
                self._waiting -= 1
            if self._closed or (s is not None and s["last"] != n):
                continue
            try:
                if owner is not None and not owner.winfo_exists():
                    continue
                if exc is not None:
                    if error is None:
                        raise exc
                    error(exc)
                elif done is not None:
                    done(res)
            except Exception:  # noqa: BLE001     come un errore in un comando di Tk: si segnala e si va avanti
                self.app.report_callback_exception(*sys.exc_info())
        if self._waiting > 0:
            self._poll()
