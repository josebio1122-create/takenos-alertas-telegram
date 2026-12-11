import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

URL = "https://takenos.com/tipo-de-cambio?lang=es"
STATE_PATH = Path("data/state.json")
SCREENSHOT_PATH = Path("takenos-bolivia.png")
THRESHOLD = float(os.getenv("THRESHOLD_BOB", "2.05"))
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()


def now_utc():
    return datetime.now(timezone.utc).isoformat()


def load_state():
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "was_above_threshold": False,
        "last_rate": None,
        "last_checked_utc": None,
        "last_alert_utc": None,
    }


def save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def telegram_send_message(text):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets.")
    response = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram no aceptó el mensaje: {payload}")


def telegram_send_photo(caption):
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets.")
    with SCREENSHOT_PATH.open("rb") as photo:
        response = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendPhoto",
            data={"chat_id": CHAT_ID, "caption": caption},
            files={"photo": photo},
            timeout=60,
        )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram no aceptó la captura: {payload}")


def click_bolivia(page):
    # La página puede mostrar el selector más de una vez en su diseño responsive.
    selectors = [
        page.get_by_text("Elegí un país", exact=False),
        page.get_by_text("Elegir país", exact=False),
        page.get_by_text("Seleccioná un país", exact=False),
    ]
    opened = False
    for locator in selectors:
        try:
            if locator.count() > 0:
                locator.first.click(timeout=5000)
                opened = True
                break
        except Exception:
            continue

    if not opened:
        raise RuntimeError("No encontré el selector «Quiero enviar dinero a / Elegí un país».")

    # Elegir Bolivia en el desplegable.
    country_names = ["Bolivia", "BOLIVIA"]
    selected = False
    for country in country_names:
        try:
            option = page.get_by_text(country, exact=True)
            option.first.wait_for(state="visible", timeout=7000)
            option.first.click(timeout=7000)
            selected = True
            break
        except Exception:
            continue

    if not selected:
        # Alternativa: buscar el texto dentro de opciones/botones visibles.
        candidates = page.locator("button, [role='option'], [role='button'], li")
        for i in range(min(candidates.count(), 150)):
            item = candidates.nth(i)
            try:
                txt = (item.inner_text(timeout=500) or "").strip()
                if txt.lower() == "bolivia":
                    item.click(timeout=5000)
                    selected = True
                    break
            except Exception:
                pass

    if not selected:
        raise RuntimeError("Se abrió el selector, pero no pude seleccionar Bolivia.")

    page.wait_for_timeout(2500)


def parse_number(raw):
    raw = raw.strip().replace(" ", "")
    # Formato latino: 2,05 o 2.050,25
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    else:
        # Si hay más de un punto, se consideran separadores de miles.
        if raw.count(".") > 1:
            raw = raw.replace(".", "")
    return float(raw)


def extract_brl_bob_rate(page):
    body = page.locator("body").inner_text(timeout=10000)
    normalized = re.sub(r"\s+", " ", body)

    # Buscamos una relación explícita BRL -> BOB en el texto renderizado.
    patterns = [
        r"(?:1\s*)?BRL\s*(?:=|→|a)\s*([0-9][0-9.,]*)\s*BOB",
        r"([0-9][0-9.,]*)\s*BOB\s*(?:por|\/)\s*(?:1\s*)?BRL",
        r"BRL.{0,100}?([0-9][0-9.,]*)\s*BOB",
        r"BOB.{0,100}?BRL.{0,50}?([0-9][0-9.,]*)",
    ]
    for pattern in patterns:
        match = re.search(pattern, normalized, flags=re.IGNORECASE)
        if match:
            value = parse_number(match.group(1))
            if 0.1 <= value <= 100:
                return value, normalized

    # Inspección de textos cortos de elementos visibles: evita tomar la tabla
    # general USD/BOB si no hay una referencia BRL en el mismo bloque.
    elements = page.locator("body *")
    for i in range(min(elements.count(), 2500)):
        element = elements.nth(i)
        try:
            text = (element.inner_text(timeout=100) or "").strip()
            if not text or len(text) > 220:
                continue
            if re.search(r"\bBRL\b", text, re.I) and re.search(r"\bBOB\b", text, re.I):
                nums = re.findall(r"(?<![A-Za-z])([0-9]+(?:[.,][0-9]+)*)", text)
                for number in nums:
                    value = parse_number(number)
                    if 0.1 <= value <= 100:
                        return value, normalized
        except Exception:
            continue

    raise RuntimeError(
        "No pude identificar una cotización BRL→BOB después de seleccionar Bolivia. "
        "No usaré otra cotización como sustituto."
    )


def main():
    if not TOKEN or not CHAT_ID:
        raise RuntimeError("Configura TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID en Settings > Secrets and variables > Actions.")

    state = load_state()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(
            viewport={"width": 1440, "height": 1200},
            device_scale_factor=1,
        )
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        click_bolivia(page)
        page.screenshot(path=str(SCREENSHOT_PATH), full_page=True)
        rate, visible_text = extract_brl_bob_rate(page)
        browser.close()

    above = rate > THRESHOLD
    previous_above = bool(state.get("was_above_threshold", False))
    checked = now_utc()

    print(f"BRL→BOB detectado: {rate:.4f}; umbral: {THRESHOLD:.2f}; supera: {above}")

    if above and not previous_above:
        caption = (
            f"🚨 RADAR TAKENOS — ALERTA\n\n"
            f"1 BRL = {rate:.4f} BOB\n"
            f"Tu límite: {THRESHOLD:.2f} BOB\n"
            f"El valor superó tu límite.\n"
            f"Revisado: {checked}\n"
            f"Fuente: {URL}"
        )
        telegram_send_photo(caption)
        state["last_alert_utc"] = checked
    elif above and previous_above:
        print("El valor continúa por encima del límite; no se repite la alerta.")
    else:
        print("El valor está en el límite o por debajo; no se envía alerta.")

    state["was_above_threshold"] = above
    state["last_rate"] = rate
    state["last_checked_utc"] = checked
    save_state(state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        # Intentar informar por Telegram, sin ocultar el error original.
        if TOKEN and CHAT_ID:
            try:
                telegram_send_message(
                    "⚠️ Radar Takenos: no pude verificar la cotización BRL→BOB. "
                    "No envié una alerta de cambio. Revisa la ejecución en GitHub Actions.\n"
                    f"Detalle: {str(exc)[:700]}"
                )
            except Exception as telegram_exc:
                print(f"También falló el aviso de Telegram: {telegram_exc}", file=sys.stderr)
        raise
