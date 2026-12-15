"""Extract the two auction rounds shown on Caixa SFI detail pages."""

import asyncio
import re
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

CAIXA_HOST = "venda-imoveis.caixa.gov.br"
CAIXA_DETAIL_PATH = "/sistema/detalhe-imovel.asp"
CAIXA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": "https://venda-imoveis.caixa.gov.br/",
}


def caixa_detail_url(property_id: str) -> str:
    return f"https://{CAIXA_HOST}{CAIXA_DETAIL_PATH}?hdnimovel={property_id}"


def _money(value: str) -> float:
    return float(value.replace(".", "").replace(",", "."))


def _parse_sfi_html(html: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    sfi_boxes = [
        box for box in soup.select(".related-box")
        if "leilão sfi" in box.get_text(" ", strip=True).casefold()
        or "leilao sfi" in box.get_text(" ", strip=True).casefold()
    ]
    if not sfi_boxes:
        return None

    dates_text = " ".join(box.get_text(" ", strip=True) for box in sfi_boxes)
    page_text = soup.get_text(" ", strip=True).replace("\xa0", " ")
    rounds = []
    for number in (1, 2):
        date_match = re.search(
            rf"Data do\s*{number}\s*[º°o]\s*Leil[aã]o\s*-\s*(\d{{2}}/\d{{2}}/\d{{4}})(?:\s*-\s*(\d{{1,2}}h\d{{2}}))?",
            dates_text,
            re.IGNORECASE,
        )
        price_match = re.search(
            rf"Valor mínimo de venda\s*{number}\s*[º°o]\s*Leil[aã]o\s*:\s*R\$\s*([\d.]+,\d{{2}})",
            page_text,
            re.IGNORECASE,
        )
        if not date_match:
            continue
        sale_date = datetime.strptime(date_match.group(1), "%d/%m/%Y").date().isoformat()
        rounds.append({
            "round": number,
            "sale_date": sale_date,
            "sale_time": date_match.group(2),
            "minimum_sale_value": _money(price_match.group(1)) if price_match else None,
        })

    if not rounds:
        return None

    appraisal_match = re.search(
        r"Valor de avaliação\s*:\s*R\$\s*([\d.]+,\d{2})", page_text, re.IGNORECASE,
    )
    return {
        "modality": "Leilão SFI",
        "appraisal_value": _money(appraisal_match.group(1)) if appraisal_match else None,
        "rounds": rounds,
    }


def _scrape_with_chrome(url: str) -> dict | None:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=False)
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_function(
                    """() => Array.from(document.querySelectorAll('.related-box'))
                      .some(box => /Leil[aã]o\\s+SFI/i.test(box.innerText || ''))""",
                    timeout=120000,
                )
            except PlaywrightTimeoutError:
                return None
            return _parse_sfi_html(page.content())
        finally:
            browser.close()


async def scrape_sfi_detail(url: str) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=CAIXA_HEADERS) as client:
            response = await client.get(url)
            response.raise_for_status()
        details = _parse_sfi_html(response.text)
    except httpx.HTTPError:
        details = None
    if details:
        return details

    # Caixa may present a Radware verification page to direct HTTP clients.
    # Open Chrome visibly so the user can complete that check, then read the page.
    try:
        return await asyncio.to_thread(_scrape_with_chrome, url)
    except (PlaywrightError, OSError, NotImplementedError):
        return None
