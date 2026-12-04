# app/backend/app/scraper/caixa_scraper.py
import httpx
from bs4 import BeautifulSoup
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re

class CaixaScraper:
    BASE_URL = "https://venda-imoveis.caixa.gov.br"

    def parse_price(self, price_str: str):
        if not price_str:
            return None
        cleaned = re.sub(r'[^\d,]', '', price_str).replace('.', '').replace(',', '.')
        try:
            return Decimal(cleaned)
        except (InvalidOperation, ValueError):
            return None

    def parse_date(self, date_str: str):
        try:
            return datetime.strptime(date_str, "%d/%m/%Y").replace(tzinfo=timezone.utc)
        except:
            return None

    def get_auction_status(self, auction_date):
        if not auction_date:
            return "unknown"
        return "active" if auction_date >= datetime.now() else "finished"

    async def get_property_ids(self):
        """Fetch all hidden inputs hdnImov* from search page"""
        url = f"{self.BASE_URL}/busca-imovel.asp"
        async with httpx.AsyncClient() as client:
            r = await client.get(url)
            soup = BeautifulSoup(r.text, "lxml")
            ids = []
            for inp in soup.find_all("input"):
                name = inp.get("name", "")
                if name.startswith("hdnImov"):
                    val = inp.get("value", "")
                    if val:
                        ids.extend(val.split("|"))
            return ids

    async def load_property_list(self, ids):
        """Send POST to carregaListaImoveis.asp and parse property list"""
        url = f"{self.BASE_URL}/sistema/carregaListaImoveis.asp"
        data = {"hdnImov": "|".join(ids)}

        async with httpx.AsyncClient() as client:
            r = await client.post(url, data=data)
            soup = BeautifulSoup(r.text, "lxml")
            properties = []

            for li in soup.select("li.group-block-item, tr"):  # ajustável se lista for <li> ou <tr>
                try:
                    text = li.get_text(" ", strip=True)
                    price_text = re.search(r'R\$\s*[\d\.,]+', text)
                    price = self.parse_price(price_text.group(0)) if price_text else None

                    link = li.find("a", onclick=True)
                    property_id = None
                    if link:
                        m = re.search(r"detalheImovel\((\d+)\)", link["onclick"])
                        if m:
                            property_id = m.group(1)

                    properties.append({
                        "property_id": property_id,
                        "title": text,
                        "sale_price": price,
                        "detail_url": f"{self.BASE_URL}/detalhes-imovel.asp?hdnimovel={property_id}",
                        "raw_data": {"list_response_html": r.text, "listing_text": text, "listing_html": str(li)},
                    })
                except:
                    continue
            return properties

    async def get_property_details(self, property_id):
        """Scrape full property details from detail page"""
        url = f"{self.BASE_URL}/detalhes-imovel.asp?hdnimovel={property_id}"
        async with httpx.AsyncClient() as client:
            r = await client.get(url)
            soup = BeautifulSoup(r.text, "lxml")
            text = soup.get_text(" ", strip=True)

            # Basic extraction via regex or parsing tables
            state = None
            city = None
            m = re.search(r"-\s*([A-Z]{2})", text)
            if m:
                state = m.group(1)

            auction_date = None
            m = re.search(r"(\d{2}/\d{2}/\d{4})", text)
            if m:
                auction_date = self.parse_date(m.group(1))

            # Other fields placeholder
            return {
                "property_id": property_id,
                "source": "Caixa",
                "title": None,
                "state": state,
                "city": city,
                "neighborhood": None,
                "address": None,
                "property_type": None,
                "area": None,
                "bedrooms": None,
                "parking_spaces": None,
                "sale_price": None,
                "evaluation_price": None,
                "discount_percentage": None,
                "accepts_financing": None,
                "accepts_fgts": None,
                "in_dispute": None,
                "auction_type": None,
                "auction_date": auction_date,
                "auction_status": None,
                "condo_fee": None,
                "condo_fee_condition": None,
                "iptu": None,
                "iptu_condition": None,
                "image_url": None,
                "detail_url": url,
                "raw_data": {"detail_response_html": r.text, "detail_text": text},
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc)
            }

    async def scrape_properties(self, limit: int = 50):
        """Full scrape flow"""
        ids = await self.get_property_ids()
        props = await self.load_property_list(ids[:limit])
        results = []
        for p in props:
            if p.get("property_id"):
                details = await self.get_property_details(p["property_id"])
                list_raw = p.get("raw_data", {})
                details["raw_data"] = {**details.get("raw_data", {}), **list_raw}
                details.update({key: value for key, value in p.items() if key != "raw_data"})
                results.append(details)
        return results
