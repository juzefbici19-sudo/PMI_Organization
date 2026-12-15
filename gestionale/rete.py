"""Accesso al gestionale dagli altri dispositivi della stessa rete (telefono, altri PC).

- Spento di base: il gestionale ascolta solo su questo PC (127.0.0.1:8765).
- Acceso: si apre anche la porta PORTA_RETE su tutte le schede di rete, e chi arriva da un altro
  dispositivo deve inserire il PIN (una volta: poi il dispositivo resta riconosciuto per 30 giorni).
- Il PIN si cambia da Impostazioni; cambiandolo, i dispositivi gia' riconosciuti devono reinserirlo.
"""
from __future__ import annotations

import io
import secrets
import socket
import threading
import time

PORTA_LOCALE = 8765
PORTA_RETE = 8766
LOCALI = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

_server = {"srv": None, "errore": ""}
_tentativi: dict[str, list[float]] = {}


def ip_locali() -> list[str]:
    """Gli indirizzi di questo PC nella rete di casa/ufficio (es. 192.168.1.20)."""
    trovati = []
    try:      # nessun dato esce: serve solo a sapere quale scheda di rete userebbe il PC
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            trovati.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in trovati:
                trovati.append(ip)
    except OSError:
        pass
    privati = [ip for ip in trovati if ip.startswith(("192.168.", "10.")) or
               (ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31)]
    return privati or [ip for ip in trovati if not ip.startswith("127.")]


def link() -> str | None:
    ips = ip_locali()
    return f"http://{ips[0]}:{PORTA_RETE}" if ips else None


def nuovo_pin() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def attivo() -> bool:
    return _server["srv"] is not None


def errore() -> str:
    return _server["errore"]


def avvia(app) -> bool:
    """Apre la porta di rete (in un thread). Ritorna False se non riesce (porta occupata...)."""
    if _server["srv"] is not None:
        return True
    from werkzeug.serving import make_server
    try:
        srv = make_server("0.0.0.0", PORTA_RETE, app, threaded=True)
    except OSError as e:
        _server["errore"] = f"La porta {PORTA_RETE} è già usata da un altro programma ({e})."
        return False
    _server.update(srv=srv, errore="")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return True


def ferma() -> None:
    srv = _server["srv"]
    _server["srv"] = None
    if srv is not None:
        threading.Thread(target=srv.shutdown, daemon=True).start()


def da_fuori(remote_addr: str | None) -> bool:
    return (remote_addr or "") not in LOCALI


def troppi_tentativi(ip: str) -> bool:
    """Massimo 5 PIN sbagliati in 5 minuti per dispositivo."""
    ora = time.time()
    _tentativi[ip] = [t for t in _tentativi.get(ip, []) if ora - t < 300]
    return len(_tentativi[ip]) >= 5


def tentativo_sbagliato(ip: str) -> None:
    _tentativi.setdefault(ip, []).append(time.time())


def qr_svg(testo: str) -> str | None:
    """QR code in SVG da mostrare in pagina (se la libreria segno e' installata)."""
    try:
        import segno
    except ImportError:
        return None
    buf = io.BytesIO()
    segno.make(testo, error="m").save(buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True)
    return buf.getvalue().decode()
