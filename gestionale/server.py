"""Il server web che fa girare il gestionale.

- Di base usa Waitress: server di produzione, piu' stabile con piu' dispositivi collegati insieme.
- Se Waitress non e' installato, o se si vuole tornare indietro, usa il server di Flask (werkzeug)
  come prima. Per tornare al vecchio server: avviare con la variabile GESTIONALE_SERVER=flask
  (es. in AVVIA_GESTIONALE.bat: set GESTIONALE_SERVER=flask) oppure disinstallare waitress.
"""
from __future__ import annotations

import logging
import os

THREADS = 8          # richieste servite insieme (PC + telefoni): piu' che sufficiente per una PMI


def usa_waitress() -> bool:
    if os.environ.get("GESTIONALE_SERVER", "").strip().lower() in ("flask", "werkzeug", "vecchio"):
        return False
    try:
        import waitress  # noqa: F401
    except ImportError:
        return False
    return True


def nome() -> str:
    return "Waitress" if usa_waitress() else "Flask (sviluppo)"


class _Server:
    """Stessa interfaccia per i due server: serve_forever() e shutdown()."""

    def __init__(self, srv, waitress: bool):
        self.srv, self.waitress = srv, waitress

    def serve_forever(self):
        if self.waitress:
            try:
                self.srv.run()
            except OSError:      # socket chiuso da shutdown(): uscita normale
                pass
        else:
            self.srv.serve_forever()

    def shutdown(self):
        if self.waitress:
            self.srv.close()
        else:
            self.srv.shutdown()


def crea(app, host: str, porta: int) -> _Server:
    """Apre la porta (OSError se e' occupata) e ritorna il server, da avviare con serve_forever()."""
    if usa_waitress():
        from waitress import create_server
        logging.getLogger("waitress.queue").setLevel(logging.ERROR)   # niente avvisi di coda in console
        srv = create_server(app, host=host, port=porta, threads=THREADS, ident="Gestionale",
                            max_request_body_size=512 * 1024 * 1024)
        return _Server(srv, True)
    from werkzeug.serving import make_server
    return _Server(make_server(host, porta, app, threaded=True), False)
