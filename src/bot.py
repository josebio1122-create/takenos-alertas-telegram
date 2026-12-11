import os, re, json, hashlib, time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

URL = os.getenv("TAKENOS_URL", "https://takenos.com/tipo-de-cambio?lang=es")
THRESHOLD = float(os.getenv("RATE_THRESHOLD", "2.05"))
STATE_FILE = Path("data/state.json")
STATE_FILE.parent.mkdir(exist_ok=True)

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

KEYWORDS = re.compile(
    r"bolivia|env[ií]o|transfer|comisi[oó]n|tarifa|tipo de cambio|cotizaci[oó]n|"
    r"qr|disponible|bob|brl|real brasile|boliviano|monto|recibir|enviar",
    re.I,
)

def telegram(method, data=None, files=None):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    if files:
        boundary = "----TakenosBoundary7MA4YWxkTrZu0gW"
        body = bytearray()
        for key, value in (data or {}).items():
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
        for key, (filename, content, mime) in files.items():
            body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode())
            body.extend(content)
            body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode())
        req = Request(url, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    else:
        payload = json.dumps(data or {}).encode()
        req = Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=45) as response:
            result = json.loads(response.read().decode())
    except (HTTPError, URLError) as exc:
        raise RuntimeError(f"Telegram API: {exc}") from exc
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API rechazó {method}: {result}")
    return result["result"]

def send_message(text):
    telegram("sendMessage", {"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": True})

def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"last_update_id": 0, "was_above": False, "page_hash": "", "baseline_set": False}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def read_takenos():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1365, "height": 1800}, device_scale_factor=1)
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4500)
            body = page.locator("body").inner_text(timeout=15000)

            # Selecciona Bolivia si el sitio no la muestra como destino.
            if not re.search(r"Quiero enviar dinero a\s*Bolivia", body, re.I):
                try:
                    candidates = page.locator("button, [role=button], [role=combobox], div, span, p")
                    for i in range(min(candidates.count(), 500)):
                        el = candidates.nth(i)
                        try:
                            txt = el.inner_text(timeout=300).strip()
                            if "Quiero enviar dinero a" in txt and el.is_visible():
                                el.click(timeout=1500)
                                page.wait_for_timeout(500)
                                break
                        except Exception:
                            continue
                    options = page.locator("button, [role=option], [role=menuitem], li, div, span")
                    for i in range(min(options.count(), 500)):
                        el = options.nth(i)
                        try:
                            if el.inner_text(timeout=300).strip() == "Bolivia" and el.is_visible():
                                el.click(timeout=1500)
                                page.wait_for_timeout(2200)
                                break
                        except Exception:
                            continue
                    body = page.locator("body").inner_text(timeout=15000)
                except Exception:
                    pass

            screenshot = page.screenshot(type="jpeg", quality=78, full_page=True)
            title = page.title()
            browser.close()
            return title, body, screenshot
        except Exception:
            browser.close()
            raise

def extract_rate(body):
    patterns = [
        r"1\s*BRL\s*=\s*([0-9]+(?:[,.][0-9]+)?)\s*BOB",
        r"([0-9]+(?:[,.][0-9]+)?)\s*BOB\s*(?:por|/)\s*1?\s*BRL",
    ]
    for pattern in patterns:
        m = re.search(pattern, body, re.I)
        if m:
            return float(m.group(1).replace(",", "."))
    return None

def relevant_text(body):
    lines = [re.sub(r"\s+", " ", line).strip() for line in body.splitlines()]
    picked = []
    for line in lines:
        if line and KEYWORDS.search(line):
            if line not in picked:
                picked.append(line)
    return "\n".join(picked[:100])

def handle_commands(state):
    updates = telegram("getUpdates", {
        "offset": state.get("last_update_id", 0) + 1,
        "timeout": 0,
        "allowed_updates": ["message"]
    })
    for update in updates:
        state["last_update_id"] = max(state.get("last_update_id", 0), update["update_id"])
        msg = update.get("message", {})
        chat = msg.get("chat", {})
        if str(chat.get("id")) != str(CHAT_ID):
            continue
        text = (msg.get("text") or "").strip().lower()
        if text in ("/start", "/help"):
            send_message(
                "🤖 Alerta Takenos está configurado.\n"
                "Comandos:\n/status — último estado guardado\n/check — solicita una revisión en la próxima ejecución\n/help — ayuda\n\n"
                "La revisión automática corre aproximadamente cada hora."
            )
        elif text == "/status":
            rate = state.get("last_rate")
            status = f"Última cotización: 1 BRL = {rate:.4f} BOB" if isinstance(rate, (int, float)) else "Todavía no hay una cotización guardada."
            send_message("📊 Estado de Alerta Takenos\n" + status + f"\nUmbral: {THRESHOLD:.2f} BOB\nÚltima revisión: {state.get('last_checked', 'sin datos')}")
        elif text == "/check":
            send_message("🔎 Solicitud recibida. Haré una revisión en esta ejecución.")
            state["force_report"] = True
    return state

def main():
    state = load_state()
    state = handle_commands(state)

    title, body, screenshot = read_takenos()
    rate = extract_rate(body)
    now = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    state["last_checked"] = now
    state["page_title"] = title
    if rate is not None:
        state["last_rate"] = rate

    relevant = relevant_text(body)
    digest = hashlib.sha256(relevant.encode("utf-8")).hexdigest()
    first_run = not state.get("baseline_set")
    changed = bool(state.get("page_hash")) and digest != state.get("page_hash")
    state["page_hash"] = digest
    state["baseline_set"] = True

    messages = []
    if rate is not None:
        above = rate > THRESHOLD
        if above and not state.get("was_above", False):
            caption = (
                f"🚨 TAKENOS SUPERÓ EL UMBRAL\n\n"
                f"🇧🇷 1 BRL = {rate:.4f} BOB 🇧🇴\n"
                f"Umbral: {THRESHOLD:.2f} BOB\n"
                f"Revisión: {now}\n\n{URL}"
            )
            telegram("sendPhoto", {"chat_id": CHAT_ID, "caption": caption},
                     {"photo": ("takenos.jpg", screenshot, "image/jpeg")})
            messages.append("Alerta de cotización enviada.")
        elif not above:
            state["was_above"] = False
        if above:
            state["was_above"] = True

    if changed and not first_run:
        summary = relevant[:3000] if relevant else "El contenido de la página cambió, pero no se detectaron líneas relevantes."
        send_message("⚠️ CAMBIO DETECTADO EN TAKENOS (Brasil → Bolivia)\n\n" + summary + f"\n\n{URL}")
        messages.append("Cambio de contenido notificado.")
    if state.pop("force_report", False):
        report = f"📊 Revisión manual\n"
        report += f"1 BRL = {rate:.4f} BOB\n" if rate is not None else "No pude extraer una cotización BRL/BOB.\n"
        report += f"Umbral: {THRESHOLD:.2f} BOB\n\n"
        report += (relevant[:2500] or "No se encontraron líneas de texto relevantes.")
        telegram("sendPhoto", {"chat_id": CHAT_ID, "caption": report[:1000]},
                 {"photo": ("takenos-revision.jpg", screenshot, "image/jpeg")})
    if rate is None:
        send_message("⚠️ La página de Takenos abrió, pero no pude identificar el valor BRL/BOB. Puede haber cambiado el diseño. Revisa el registro de GitHub Actions.")
    if first_run:
        send_message("✅ Alerta Takenos inició el monitoreo. Guardé la primera lectura como referencia; desde ahora avisaré sobre cambios relevantes y cruces del umbral.")
    save_state(state)
    print(json.dumps({"ok": True, "rate": rate, "changed": changed, "notices": messages, "checked": now}, ensure_ascii=False))

if __name__ == "__main__":
    main()
