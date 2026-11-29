import os
import json
import time
import logging
from datetime import datetime
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests as req_lib

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By

os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(
            f"logs/scraper_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
            encoding="utf-8",
        ),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

PROXY_PREFIX = os.environ.get("PROXY_PREFIX", "")
MIN_NUMBER, MAX_NUMBER = 503, 535
OUTPUT_FILE, STATS_FILE = "playlist.m3u", "stats.json"
STREAM_WAIT = 15
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

PAGES = [
    {"slug": "matches?id=bein-sports-1",     "name": "beIN Sports 1",     "group": "Spor"},
    {"slug": "matches?id=bein-sports-2",     "name": "beIN Sports 2",     "group": "Spor"},
    {"slug": "matches?id=bein-sports-3",     "name": "beIN Sports 3",     "group": "Spor"},
    {"slug": "matches?id=bein-sports-4",     "name": "beIN Sports 4",     "group": "Spor"},
    {"slug": "matches?id=bein-sports-5",     "name": "beIN Sports 5",     "group": "Spor"},
    {"slug": "matches?id=bein-sports-max-1", "name": "beIN Sports Max 1", "group": "Spor"},
    {"slug": "matches?id=bein-sports-max-2", "name": "beIN Sports Max 2", "group": "Spor"},
    {"slug": "matches?id=s-sport",           "name": "S Sport",           "group": "Spor"},
    {"slug": "matches?id=s-sport-2",         "name": "S Sport 2",         "group": "Spor"},
    {"slug": "matches?id=a-spor",            "name": "A Spor",            "group": "Spor"},
    {"slug": "matches?id=tivibu-spor-1",     "name": "Tivibu Spor 1",     "group": "Spor"},
    {"slug": "matches?id=tivibu-spor-2",     "name": "Tivibu Spor 2",     "group": "Spor"},
    {"slug": "matches?id=tivibu-spor-3",     "name": "Tivibu Spor 3",     "group": "Spor"},
    {"slug": "matches?id=tivibu-spor-4",     "name": "Tivibu Spor 4",     "group": "Spor"},
]


def _probe_url(url: str, headers: dict) -> str | None:
    try:
        resp = req_lib.get(url, headers=headers, timeout=6, allow_redirects=True)
        if resp.status_code == 200:
            parsed = urlparse(resp.url)
            if parsed.scheme and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"
            return url.rstrip("/")
    except req_lib.RequestException as exc:
        log.debug("URL kontrol hatası (%s): %s", url, exc)
    return None


def resolve_base_url() -> str:
    headers = {"User-Agent": USER_AGENT}
    env_url = os.environ.get("TARGET_URL", "").strip()

    if env_url:
        checked = _probe_url(env_url, headers)
        if checked:
            log.info("TARGET_URL doğrulandı: %s", checked)
            return checked
        log.warning("TARGET_URL erişilemedi (%s), otomatik aramaya geçiliyor...", env_url)

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = {
            pool.submit(_probe_url, f"https://atomsportv{i}.top", headers): i
            for i in range(MIN_NUMBER, MAX_NUMBER + 1)
        }
        for future in as_completed(futures):
            found = future.result()
            if found:
                pool.shutdown(wait=False, cancel_futures=True)
                return found

    return env_url.rstrip("/") if env_url else f"https://atomsportv{MIN_NUMBER}.top"


def is_m3u8(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    lower = url.lower()
    return lower.endswith(".m3u8") or ".m3u8?" in lower


def get_driver():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--ignore-certificate-errors")
    options.add_argument("--window-size=1920,1080")
    options.add_argument(f"--user-agent={USER_AGENT}")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    chrome_bin = os.environ.get("CHROME_BIN", "/usr/bin/google-chrome")
    if os.path.exists(chrome_bin):
        options.binary_location = chrome_bin

    chromedriver_path = os.environ.get("CHROMEDRIVER_PATH", "/usr/local/bin/chromedriver")
    service = Service(executable_path=chromedriver_path)

    driver = webdriver.Chrome(service=service, options=options)
    driver.execute_cdp_cmd("Network.enable", {})
    driver.execute_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    return driver


def _try_play_in_current_context(driver) -> bool:
    clicked = False
    for v in driver.find_elements(By.TAG_NAME, "video"):
        try:
            driver.execute_script(
                "arguments[0].muted = true; arguments[0].play();", v
            )
            clicked = True
        except Exception as exc:
            log.debug("video.play() hatası: %s", exc)

    selectors = [
        ".play-button", ".btn-play", "#play-button",
        ".jw-icon-playback", ".vjs-play-button",
        "[aria-label='Play']", "button.play", ".overlay-play",
    ]
    for sel in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, sel):
                if el.is_displayed():
                    driver.execute_script("arguments[0].click();", el)
                    clicked = True
                    break
        except Exception as exc:
            log.debug("Buton tıklama hatası (%s): %s", sel, exc)
    return clicked


def click_play(driver, depth: int = 0, max_depth: int = 2):
    if depth > max_depth:
        return
    _try_play_in_current_context(driver)

    for frame in driver.find_elements(By.TAG_NAME, "iframe"):
        try:
            driver.switch_to.frame(frame)
            click_play(driver, depth + 1, max_depth)
        except Exception as exc:
            log.debug("iframe geçiş hatası: %s", exc)
        finally:
            driver.switch_to.parent_frame()


def find_m3u8_in_dom(driver) -> str | None:
    script = """
        for (let v of document.querySelectorAll('video')) {
            if (v.src && v.src.includes('.m3u8')) return v.src;
            if (v.currentSrc && v.currentSrc.includes('.m3u8')) return v.currentSrc;
        }
        let m = document.documentElement.innerHTML.match(/https?:\\/\\/[^\\s'"]+\\.m3u8[^\\s'"]*/i);
        return m ? m[0] : null;
    """
    try:
        found = driver.execute_script(script)
        if is_m3u8(found):
            return found
    except Exception as exc:
        log.debug("DOM tarama hatası: %s", exc)

    for frame in driver.find_elements(By.TAG_NAME, "iframe"):
        try:
            driver.switch_to.frame(frame)
            found = find_m3u8_in_dom(driver)
            if found:
                return found
        except Exception as exc:
            log.debug("iframe DOM tarama hatası: %s", exc)
        finally:
            driver.switch_to.parent_frame()
    return None


def _extract_m3u8_from_perf_logs(driver, fallback_referer: str) -> dict | None:
    try:
        entries = driver.get_log("performance")
    except Exception as exc:
        log.debug("Performance log okunamadı: %s", exc)
        return None

    for entry in entries:
        try:
            msg = json.loads(entry.get("message", "{}")).get("message", {})
            method = msg.get("method", "")
            params = msg.get("params", {})

            if method == "Network.requestWillBeSent":
                req = params.get("request", {})
                url = req.get("url")
                if is_m3u8(url):
                    headers = req.get("headers") or {}
                    referer = headers.get("Referer") or headers.get("referer") or fallback_referer
                    return {"url": url, "referer": referer}

            elif method == "Network.responseReceived":
                url = (params.get("response") or {}).get("url")
                if is_m3u8(url):
                    return {"url": url, "referer": fallback_referer}
        except Exception as exc:
            log.debug("Log kaydı işlenemedi: %s", exc)
    return None


def scrape_page(driver, page: dict, base_url: str) -> dict | None:
    url = f"{base_url}/{page['slug']}"
    log.info("Kanal taranıyor: %s -> %s", page["name"], url)

    # Önceki sayfanın birikmiş loglarını temizle
    try:
        driver.get_log("performance")
    except Exception:
        pass

    driver.get(url)
    time.sleep(2)
    click_play(driver)

    start = time.monotonic()
    while time.monotonic() - start < STREAM_WAIT:
        found = _extract_m3u8_from_perf_logs(driver, fallback_referer=url)
        if found:
            log.info("Ağ logundan M3U8 bulundu: %s", found["url"])
            return found
        time.sleep(0.5)

    dom_url = find_m3u8_in_dom(driver)
    if dom_url:
        log.info("DOM üzerinden M3U8 bulundu: %s", dom_url)
        return {"url": dom_url, "referer": url}

    log.warning("M3U8 bulunamadı: %s", page["name"])
    return None


def create_m3u(channels: list[dict]) -> str:
    lines = [
        "#EXTM3U\n",
        f"# Guncelleme: {datetime.now().isoformat()}\n",
        f"# Toplam: {len(channels)}\n\n",
    ]
    for ch in channels:
        lines.append(
            f'#EXTINF:-1 tvg-name="{ch["name"]}" group-title="{ch["group"]}",{ch["name"]}\n'
        )
        if ch.get("referer"):
            lines.append(f'#EXTVLCOPT:http-referrer={ch["referer"]}\n')
        lines.append(f"{PROXY_PREFIX}{ch['url']}\n\n")
    return "".join(lines)


def write_json_atomic(path: str, payload: dict):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


def write_text_atomic(path: str, content: str):
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp_path, path)


def main():
    base_url = resolve_base_url()
    log.info("Aktif BASE_URL: %s | Taranacak kanal sayısı: %d", base_url, len(PAGES))

    driver = get_driver()
    channels = []

    try:
        for idx, page in enumerate(PAGES, 1):
            log.info("[%d/%d] İşleniyor...", idx, len(PAGES))
            try:
                stream = scrape_page(driver, page, base_url)
            except Exception as exc:
                log.warning("Tarayıcı hatası (%s), sürücü yeniden başlatılıyor: %s", page["name"], exc)
                driver.quit()
                driver = get_driver()
                stream = scrape_page(driver, page, base_url)

            if stream:
                channels.append({
                    "name": page["name"],
                    "url": stream["url"],
                    "referer": stream["referer"],
                    "group": page["group"],
                })
            time.sleep(1)
    finally:
        driver.quit()

    if not channels:
        log.error("Hiçbir kanal bulunamadı! Mevcut %s dosyası korundu.", OUTPUT_FILE)
        write_json_atomic(
            STATS_FILE,
            {
                "base_url": base_url,
                "last_attempt": datetime.now().isoformat(),
                "status": "empty_preserved",
                "total_channels": 0,
            },
        )
        return

    write_text_atomic(OUTPUT_FILE, create_m3u(channels))
    write_json_atomic(
        STATS_FILE,
        {
            "base_url": base_url,
            "last_update": datetime.now().isoformat(),
            "status": "ok",
            "total_channels": len(channels),
            "channels": channels,
        },
    )
    log.info("Tamamlandı: %d/%d kanal kaydedildi -> %s", len(channels), len(PAGES), OUTPUT_FILE)


if __name__ == "__main__":
    main()
