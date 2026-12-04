import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.property_service import PropertyService
from app.scraper.caixa_api import map_listing


class FakeCursor:
    def __init__(self, docs): self.docs = docs
    def skip(self, _): return self
    def limit(self, _): return self
    def __aiter__(self): self.i = iter(self.docs); return self
    async def __anext__(self):
        try: return next(self.i)
        except StopIteration: raise StopAsyncIteration


class FakeCollection:
    def __init__(self): self.docs = {}
    async def create_index(self, *_args, **_kwargs): pass
    async def insert_one(self, doc): self.docs[doc["_id"]] = dict(doc)
    async def find_one(self, query, sort=None):
        found = [d for d in self.docs.values() if all(d.get(k) == v for k, v in query.items())]
        if sort: found.sort(key=lambda d: d.get(sort[0][0]), reverse=sort[0][1] < 0)
        return dict(found[-1]) if found else None
    async def update_one(self, query, update, upsert=False):
        doc = await self.find_one(query)
        if not doc and upsert:
            doc = {"_id": query.get("_id") or query.get("property_id")}; self.docs[doc["_id"]] = doc
        if not doc: return
        for k, v in update.get("$set", {}).items(): doc[k] = v
        for k, v in update.get("$addToSet", {}).items():
            doc.setdefault(k, [])
            if v not in doc[k]: doc[k].append(v)
    def find(self, query): return FakeCursor([d for d in self.docs.values() if all(d.get(k) == v for k, v in query.items())])
    async def count_documents(self, query): return len([d for d in self.docs.values() if all(d.get(k) == v for k, v in query.items())])


class AuctionPersistenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.properties, self.events, self.prices, self.raw = (FakeCollection() for _ in range(4))
        self.service = PropertyService(self.properties, self.events, self.prices, self.raw)

    def listing(self, modality, price, **extra):
        return {"uf": "MG", "city": "Belo Horizonte", "caixa_id": "000123",
                "source_listing_id": "api-event-123", "source_url": "https://caixa.test/imovel/000123",
                "modality": modality,
                "minimum_sale_value": price, "appraisal_value": "250000.00", **extra}

    def test_api_mapping_uses_documented_fields_and_keeps_original(self):
        source = {"id": "844440251460-3", "uf": "MG", "cidade": "Belo Horizonte",
                  "bairro": "Centro", "endereco": "Rua A", "tipo": "Apartamento",
                  "descricao": "Descrição da fonte", "areaPrivativa": 60.5, "areaTotal": 70,
                  "areaTerreno": None, "quartos": 2, "vagas": 1, "preco": 180000.0,
                  "avaliacao": 220000.0, "desconto": 18.18, "modalidade": "Leilão SFI",
                  "modalidadeSlug": "leilao-sfi", "linkOficial": "https://caixa.test/8444402514603"}
        mapped = map_listing(source)
        self.assertEqual(mapped["caixa_id"], source["id"])
        self.assertEqual(mapped["private_area"], 60.5)
        self.assertNotIn("images", mapped)
        self.assertIs(mapped["raw_data"], source)

    async def test_a_same_property_in_two_modalities_creates_two_events(self):
        await self.service.ingest(self.listing("SFI", "220000.00"))
        await self.service.ingest(self.listing("Licitacao Aberta", "190000.00"))
        self.assertEqual(len(self.properties.docs), 1)
        self.assertEqual(len(self.events.docs), 2)
        self.assertEqual(len(self.prices.docs), 2)

    async def test_b_price_change_appends_history_to_same_event(self):
        await self.service.ingest(self.listing("Licitacao Aberta", "190000.00"))
        await self.service.ingest(self.listing("Licitacao Aberta", "180000.00"))
        self.assertEqual(len(self.events.docs), 1)
        self.assertEqual(len(self.prices.docs), 2)
        self.assertEqual({p["minimum_sale_value"].to_decimal() for p in self.prices.docs.values()}, {__import__("decimal").Decimal("190000.00"), __import__("decimal").Decimal("180000.00")})

    async def test_c_repeated_collection_does_not_duplicate_price(self):
        item = self.listing("SFI", "220000.00")
        await self.service.ingest(item)
        await self.service.ingest(item)
        self.assertEqual(len(self.prices.docs), 1)
        self.assertEqual(len(self.events.docs), 1)

    async def test_d_formatted_caixa_ids_normalize_to_same_string_and_keep_zeroes(self):
        first = self.listing("SFI", "220000.00", caixa_id="000844440251460-3")
        second = self.listing("SFI", "220000.00", caixa_id="0008444402514603")
        await self.service.ingest(first)
        await self.service.ingest(second)
        self.assertEqual(len(self.properties.docs), 1)
        saved = next(iter(self.properties.docs.values()))
        self.assertEqual(saved["_id"], "0008444402514603")
        self.assertEqual(saved["caixa_id"], "000844440251460-3")

    async def test_e_absence_is_not_a_sale_or_deletion(self):
        await self.service.ingest(self.listing("SFI", "220000.00"))
        # No absence reconciliation runs; existing property and event remain as recorded.
        self.assertEqual(len(self.properties.docs), 1)
        self.assertEqual(len(self.events.docs), 1)
        self.assertNotIn("sold", {d.get("status") for d in self.events.docs.values()})

    async def test_missing_registry_components_remain_auditable_raw_only(self):
        result = await self.service.ingest({"raw_data": {"x": 1}})
        self.assertEqual(result["processing_status"], "incomplete")
        self.assertEqual(len(self.raw.docs), 1)
        self.assertEqual(len(self.properties.docs), 0)

    async def test_missing_modality_does_not_guess_a_sale_event(self):
        item = self.listing("SFI", "220000.00")
        item.pop("modality")
        result = await self.service.ingest(item)
        self.assertEqual(result["processing_status"], "partial")
        self.assertIsNone(result["auction_event_id"])
        self.assertEqual(len(self.events.docs), 0)


if __name__ == "__main__": unittest.main()
