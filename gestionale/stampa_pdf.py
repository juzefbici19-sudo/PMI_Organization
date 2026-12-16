"""PDF dei documenti (es. il preventivo da mandare su WhatsApp) con il browser gia' installato sul PC.

Su Windows c'e' sempre Microsoft Edge: lo si avvia "senza finestra" (headless) e gli si fa stampare la
pagina in un file PDF, con un profilo temporaneo che non tocca quello dell'utente. Niente programmi in piu'.
Se il browser non c'e' o non risponde, chi chiama mostra la stampa del browser ("Salva come PDF").
Per usare un altro browser: variabile d'ambiente GESTIONALE_BROWSER_PDF con il percorso dell'eseguibile.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ATTESA_SECONDI = 60


class ErrorePdf(RuntimeError):
    pass


def trova_browser() -> str | None:
    scelto = os.environ.get("GESTIONALE_BROWSER_PDF", "").strip()
    if scelto and Path(scelto).is_file():
        return scelto
    for var in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if not base:
            continue
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            p = Path(base) / rel
            if p.is_file():
                return str(p)
    for nome in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        trovato = shutil.which(nome)
        if trovato:
            return trovato
    return None


def html_in_pdf(html: str, *, browser: str | None = None, attesa: int = ATTESA_SECONDI) -> bytes:
    """La pagina HTML (completa: stili e disegni dentro la pagina) stampata in PDF, formato A4."""
    exe = browser or trova_browser()
    if not exe:
        raise ErrorePdf("non trovo Edge o Chrome su questo PC per creare il PDF.")
    with tempfile.TemporaryDirectory(prefix="gestionale_pdf_", ignore_cleanup_errors=True) as cartella:
        d = Path(cartella)
        sorgente, uscita = d / "documento.html", d / "documento.pdf"
        sorgente.write_text(html, encoding="utf-8")
        cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", "--disable-sync", f"--user-data-dir={d / 'profilo'}",
               "--no-pdf-header-footer", "--print-to-pdf-no-header", f"--print-to-pdf={uscita}",
               sorgente.as_uri()]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")          # Linux da amministratore (server, prove)
        opzioni = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=attesa,
                           check=False, **opzioni)
        except subprocess.TimeoutExpired as e:
            raise ErrorePdf("il browser non ha finito il PDF in tempo.") from e
        except OSError as e:
            raise ErrorePdf(f"non riesco ad avviare il browser per il PDF ({e}).") from e
        if not uscita.is_file() or uscita.stat().st_size == 0:
            raise ErrorePdf("il browser non ha creato il PDF.")
        return uscita.read_bytes()
