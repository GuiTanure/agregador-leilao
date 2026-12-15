"""Scrape event dates, prices and registry details from Caixa property pages."""

import asyncio
import re
import unicodedata
from datetime import datetime

import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError

CAIXA_HOST = "venda-imoveis.caixa.gov.br"
CAIXA_DETAIL_PATH = "/sistema/detalhe-imovel.asp"
CAIXA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://venda-imoveis.caixa.gov.br/",
}


def caixa_detail_url(property_id: str) -> str:
    return f"https://{CAIXA_HOST}{CAIXA_DETAIL_PATH}?hdnimovel={property_id}"


def _plain(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return text.replace("º", "o").replace("°", "o").casefold()


def _money(value: str) -> float:
    return float(value.replace(".", "").replace(",", "."))


def _field_values(soup: BeautifulSoup) -> dict[str, str]:
    found = {}
    for span in soup.select(".content span"):
        strong = span.find("strong")
        if not strong:
            continue
        value = strong.get_text(" ", strip=True)
        whole = span.get_text(" ", strip=True)
        label = _plain(whole.rsplit(value, 1)[0]).strip(" :=")
        if label:
            found[label] = value
    return found


def _parse_caixa_html(html: str, requested_modality: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    requested = _plain(requested_modality)
    mode = "sfi" if "sfi" in requested else "licitacao aberta"
    boxes = [
        box for box in soup.select(".related-box")
        if mode in _plain(box.get_text(" ", strip=True))
    ]
    if not boxes:
        return None

    dates_text = " ".join(box.get_text(" ", strip=True) for box in boxes)
    page_text = _plain(soup.get_text(" ", strip=True).replace("\xa0", " "))
    appraisal_match = re.search(r"valor de avaliacao\s*:\s*r\$\s*([\d.]+,\d{2})", page_text)
    details = {
        "modality": "Leilão SFI" if mode == "sfi" else "Licitação Aberta",
        "appraisal_value": _money(appraisal_match.group(1)) if appraisal_match else None,
    }

    if mode == "sfi":
        rounds = []
        for number in (1, 2):
            date_match = re.search(
                rf"data do\s*{number}o\s*leilao\s*-\s*(\d{{2}}/\d{{2}}/\d{{4}})(?:\s*-\s*(\d{{1,2}}h\d{{2}}))?",
                _plain(dates_text),
            )
            price_match = re.search(
                rf"valor minimo de venda\s*{number}o\s*leilao\s*:\s*r\$\s*([\d.]+,\d{{2}})",
                page_text,
            )
            if not date_match:
                continue
            rounds.append({
                "round": number,
                "sale_date": datetime.strptime(date_match.group(1), "%d/%m/%Y").date().isoformat(),
                "sale_time": date_match.group(2),
                "minimum_sale_value": _money(price_match.group(1)) if price_match else None,
            })
        if not rounds:
            return None
        details["rounds"] = rounds
        return details

    date_match = re.search(
        r"data da licitacao aberta\s*-\s*(\d{2}/\d{2}/\d{4})(?:\s*-\s*(\d{1,2}h\d{2}))?",
        _plain(dates_text),
    )
    price_match = re.search(
        r"valor minimo de venda\s*:\s*r\$\s*([\d.]+,\d{2})", page_text,
    )
    if not date_match:
        return None
    details.update({
        "sale_date": datetime.strptime(date_match.group(1), "%d/%m/%Y").date().isoformat(),
        "sale_time": date_match.group(2),
        "minimum_sale_value": _money(price_match.group(1)) if price_match else None,
    })
    discount_match = re.search(r"desconto de\s*([\d.,]+)\s*%", page_text)
    if discount_match:
        details["discount_percentage"] = _money(discount_match.group(1))

    fields = _field_values(soup)
    for label, key in (
        ("tipo de imovel", "property_type"),
        ("numero do imovel", "property_id"),
        ("matricula(s)", "matricula"),
        ("matriculas", "matricula"),
        ("comarca", "comarca"),
        ("oficio", "oficio"),
        ("inscricao imobiliaria", "property_registration_number"),
    ):
        if label in fields:
            details[key] = fields[label].strip()

    for label, key in (("quartos", "bedrooms"), ("area total", "total_area"), ("area privativa", "private_area")):
        raw = fields.get(label)
        if not raw:
            continue
        number_match = re.search(r"[\d.,]+", raw)
        if not number_match:
            continue
        number = _money(number_match.group(0))
        details[key] = int(number) if key == "bedrooms" else number
    return details


def _scrape_with_chrome(url: str, modality: str) -> dict | None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    target = "leilao sfi" if "sfi" in _plain(modality) else "licitacao aberta"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=False)
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_function(
                    """target => Array.from(document.querySelectorAll('.related-box')).some(box =>
                      (box.innerText || '').normalize('NFD').replace(/[\\u0300-\\u036f]/g, '')
                        .toLowerCase().includes(target))""",
                    arg=target,
                    timeout=120000,
                )
            except PlaywrightTimeoutError:
                return None
            return _parse_caixa_html(page.content(), modality)
        finally:
            browser.close()


async def scrape_caixa_detail(url: str, modality: str) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=CAIXA_HEADERS) as client:
            response = await client.get(url)
            response.raise_for_status()
        details = _parse_caixa_html(response.text, modality)
    except (httpx.HTTPError, ValueError):
        details = None
    if details:
        return details

    # Caixa may present a Radware verification page to direct HTTP clients.
    # Open Chrome visibly so the user can complete that check, then read the page.
    try:
        return await asyncio.to_thread(_scrape_with_chrome, url, modality)
    except (PlaywrightError, OSError, NotImplementedError, ValueError):
        return None
