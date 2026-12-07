import unittest
from unittest.mock import patch
from datetime import date
from decimal import Decimal
from datetime import datetime, timedelta

from bson.decimal128 import Decimal128

from app.services.itbi_importer import (
    normalize_transaction,
    parse_decimal,
    parse_transaction_date,
    property_category,
    resource_reference_month,
    select_resources,
    ITBIImporter,
)
from app.services.market_valuation import (
    MarketValuationService,
    _area_score,
    _cap_building_weights,
    _candidate_reasons,
    _comparable_stats,
    _recency_score,
    _without_outliers,
    _limit_similar_by_building,
    regional_for_neighborhood,
    _stats,
)
from app.services.geocoding import distance_km, resolve_coordinates


class ITBINormalizationTests(unittest.TestCase):
    def test_regional_mapping_places_coracao_eucaristico_in_noroeste_no4(self):
        territory = regional_for_neighborhood("Coração Eucarístico")
        self.assertEqual(territory["regional"], "NOROESTE")
        self.assertEqual(territory["code"], "NO4")
        self.assertIn("CORACAO EUCARISTICO", territory["neighborhoods"])
        self.assertIn("PADRE EUSTAQUIO", territory["neighborhoods"])

    def test_brazilian_money_formats(self):
        self.assertEqual(parse_decimal("1.234.567,89"), Decimal("1234567.89"))
        self.assertEqual(parse_decimal("430000"), Decimal("430000"))
        self.assertEqual(parse_decimal("79,6"), Decimal("79.6"))
        self.assertIsNone(parse_decimal("sem valor"))

    def test_date_column_variants(self):
        self.assertEqual(parse_transaction_date("01/09/2026").date(), date(2026, 9, 1))
        row = {"Endereco": "R AFONSO PENA 10", "Bairro": "Centro", "Data Quitacao Transacao": "01/09/2026",
               "Valor Declarado": "430000", "Valor Base Calculo": "440000", "Area Construida Adquirida": "79,6",
               "Area Adquirida (Unidades Somadas)": "79,6", "Fracao Ideal Adquirida": "0,008271",
               "Tipo Construtivo Preponderante": "AP", "Zona Uso": "ZCBH"}
        resource = {"id": "monthly-resource", "url": "https://example.test/itbi_202609.csv"}
        normalized = normalize_transaction(row, resource)
        self.assertEqual(normalized["reference_month"], "2026-09")
        self.assertEqual(normalized["transaction_date"].date(), date(2026, 9, 1))
        self.assertEqual(normalized["declared_value"], Decimal("430000"))
        self.assertEqual(normalized["comparison_area"], Decimal("79.6"))
        self.assertEqual(normalized["property_category"], "apartamento")
        self.assertEqual(normalized["usage_zone"], "ZCBH")
        self.assertEqual(normalized["raw_data"], row)

    def test_partial_built_area_is_not_assumed_to_be_full_unit(self):
        resource = {"id": "resource"}
        base = {"Endereco Completo": "RUA A 10", "Data Quitacao": "01/01/2026", "Valor Declarado": "200000",
                "Area Construida Adquirida": "60", "Tipo Construtivo Preponderante": "AP"}
        partial = normalize_transaction({**base, "Fracao Ideal Adquirida": "0,5"}, resource)
        whole = normalize_transaction({**base, "Fracao Ideal Adquirida": "1"}, resource)
        self.assertIsNone(partial["comparison_area"])
        self.assertEqual(partial["area_exclusion_reason"], "built_area_integral_area_not_confirmed_by_fraction_or_units_area")
        self.assertEqual(whole["comparison_area"], Decimal("60"))

    def test_area_sum_is_preferred_even_when_ideal_fraction_is_condominium_share(self):
        row = {"Endereco Completo": "RUA A 10", "Data Quitacao": "01/01/2026", "Valor Declarado": "200000",
               "Area Construida Adquirida": "79,6", "Area Adquirida Unidades Somadas": "79,6",
               "Fracao Ideal Adquirida": "0,008271", "Tipo Construtivo Preponderante": "AP"}
        normalized = normalize_transaction(row, {"id": "resource"})
        self.assertEqual(normalized["comparison_area"], Decimal("79.6"))
        self.assertEqual(normalized["area_basis"], "acquired_units_area")

    def test_resource_month_is_read_from_filename_not_resource_uuid(self):
        resource = {"id": "new", "name": "2026 Setembro ITBI", "url": "https://ckan.test/abc-202609.csv", "format": "CSV"}
        self.assertEqual(resource_reference_month(resource), "2026-09")
        selected = select_resources([
            resource,
            {"id": "old", "name": "01/2008 a 05/2024 - ITBI Relatórios", "format": "CSV", "url": "https://x/archive.csv", "datastore_active": True},
            {"id": "pdf", "format": "PDF", "url": "https://x/dicionario.pdf"},
        ], date(2023, 1, 1))
        self.assertEqual({item["id"] for item in selected}, {"old", "new"})

    def test_distinct_ckan_rows_at_same_address_have_distinct_fingerprints(self):
        resource = {"id": "monthly-resource"}
        first = normalize_transaction({"_id": 1, "Endereco": "R A 10", "Valor Declarado": "100", "Data Quitacao": "01/01/2026"}, resource)
        repeated = normalize_transaction({"_id": 1, "Endereco": "R A 10", "Valor Declarado": "100", "Data Quitacao": "01/01/2026"}, resource)
        another_sale = normalize_transaction({"_id": 2, "Endereco": "R A 10", "Valor Declarado": "100", "Data Quitacao": "01/01/2026"}, resource)
        self.assertEqual(first["fingerprint"], repeated["fingerprint"])
        self.assertNotEqual(first["fingerprint"], another_sale["fingerprint"])


class ComparableCalculationTests(unittest.TestCase):
    def test_filter_requires_same_type_and_area_within_twenty_percent(self):
        low, high = Decimal("53.6"), Decimal("80.4")
        base = {"declared_value": Decimal("400000"), "comparison_area": Decimal("70"), "property_category": "apartamento"}
        self.assertIsNone(_candidate_reasons(base, "apartamento", low, high))
        self.assertEqual(_candidate_reasons({**base, "property_category": "casa"}, "apartamento", low, high), "different_property_type")
        self.assertEqual(_candidate_reasons({**base, "comparison_area": Decimal("90")}, "apartamento", low, high), "outside_area_tolerance")

    def test_statistics_and_estimates_use_declared_value_per_sqm(self):
        # Production comparables serialize Decimal values to strings for Mongo/JSON.
        transactions = [{"price_per_sqm": value} for value in ("5000", "6000", "7000")]
        stats = _comparable_stats(transactions, Decimal("60"))
        self.assertEqual(stats["mean_price_per_sqm"], "6000")
        self.assertEqual(stats["median_price_per_sqm"], "6000.0")
        self.assertEqual(stats["median_estimated_value"], "360000.0")
        self.assertEqual(stats["estimated_value_range"]["low"], "312000.0")

    def test_iqr_flags_extreme_values_without_removing_them_silently(self):
        comps = [{"price_per_sqm": str(value)} for value in ("5000", "5100", "5200", "5300", "90000")]
        retained, excluded = _without_outliers(comps)
        self.assertEqual(len(retained), 4)
        self.assertEqual(len(excluded), 1)
        self.assertEqual(excluded[0]["exclusion_reason"], "outside_1.5_iqr_price_per_sqm")

    def test_property_type_mapping_does_not_mix_house_and_apartment(self):
        self.assertEqual(property_category("AP"), "apartamento")
        self.assertEqual(property_category("Apartamento"), "apartamento")
        self.assertEqual(property_category("Casa"), "casa")

    def test_area_similarity_uses_forty_percent_range(self):
        self.assertEqual(_area_score(Decimal("100"), Decimal("100")), Decimal("1"))
        self.assertEqual(_area_score(Decimal("100"), Decimal("140")), Decimal("0"))

    def test_recency_weight_has_two_year_half_life(self):
        score = _recency_score(datetime(2024, 1, 1), datetime(2026, 1, 1))
        self.assertAlmostEqual(float(score), 0.5, delta=0.003)

    def test_building_weight_is_capped_and_distributed_across_transactions(self):
        comparables = []
        for index, building in enumerate(("A", "A", "A", "A", "A", "B", "C", "D")):
            comparables.append({"building_id": building, "similarity_score": "90", "price_per_sqm": "5000"})
        weighted = _cap_building_weights(comparables)
        weights_by_building = {}
        for item in weighted:
            weights_by_building[item["building_id"]] = weights_by_building.get(item["building_id"], Decimal(0)) + Decimal(item["normalized_weight"])
        self.assertLessEqual(weights_by_building["A"], Decimal("0.2500001"))
        self.assertAlmostEqual(float(sum(weights_by_building.values())), 1.0, places=7)

    def test_building_weights_still_sum_to_one_when_fewer_than_four_buildings_exist(self):
        comparables = [{"building_id": "A", "similarity_score": "90"},
                       {"building_id": "A", "similarity_score": "80"},
                       {"building_id": "B", "similarity_score": "50"}]
        weighted = _cap_building_weights(comparables)
        self.assertAlmostEqual(sum(Decimal(item["normalized_weight"]) for item in weighted), Decimal(1), places=7)

    def test_fewer_buildings_do_not_receive_equal_weight_when_transaction_counts_differ(self):
        comparables = [
            {"building_id": "A", "similarity_score": "90"},
            {"building_id": "A", "similarity_score": "90"},
            {"building_id": "A", "similarity_score": "90"},
            {"building_id": "A", "similarity_score": "90"},
            {"building_id": "B", "similarity_score": "90"},
        ]
        weighted = _cap_building_weights(comparables)
        weights = {}
        for item in weighted:
            weights[item["building_id"]] = weights.get(item["building_id"], Decimal(0)) + Decimal(item["normalized_weight"])
        self.assertAlmostEqual(float(weights["A"]), 2 / 3, places=7)
        self.assertAlmostEqual(float(weights["B"]), 1 / 3, places=7)

    def test_stats_separate_comparable_total_values_from_subject_estimate(self):
        rows = [
            {"building_id": "A", "price_per_sqm": "6000", "declared_value": "300000", "normalized_weight": "0.75"},
            {"building_id": "B", "price_per_sqm": "4000", "declared_value": "200000", "normalized_weight": "0.25"},
        ]
        stats = _stats(rows, Decimal("40"), 5, {"level": "baixa"})
        self.assertEqual(stats["weighted_comparable_declared_value"], "275000.00")
        self.assertEqual(stats["weighted_estimated_value"], "220000.00")

    def test_comparable_cap_limits_group_size_and_round_robins_buildings(self):
        rows = [{"building_id": "A", "similarity_score": "99", "fingerprint": f"a{index}"} for index in range(25)]
        rows.extend([{"building_id": "B", "similarity_score": "80", "fingerprint": "b1"}])
        selected = _limit_similar_by_building(rows, limit=20)
        self.assertEqual(len(selected), 20)
        self.assertEqual(selected[0]["building_id"], "A")
        self.assertEqual(selected[1]["building_id"], "B")

    def test_geographic_distance_uses_haversine_kilometres(self):
        distance = distance_km({"latitude": -19.92, "longitude": -43.94}, {"latitude": -19.93, "longitude": -43.94})
        self.assertAlmostEqual(distance, 1.11, delta=0.08)


class ImportProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_geocoding_reuses_cached_coordinates_without_network(self):
        class Cache:
            async def find_one(self, _query):
                return {"status": "resolved", "latitude": -19.92, "longitude": -43.94}

        result = await resolve_coordinates(
            None, "Rua A, 1", "Centro", "Belo Horizonte", "MG", Cache(), None
        )
        self.assertEqual((result["latitude"], result["longitude"]), (-19.92, -43.94))

    async def test_resource_reports_progress_while_scanning_rows(self):
        class Imports:
            async def find_one(self, _query):
                return None

            async def update_one(self, *_args, **_kwargs):
                return None

        class Importer(ITBIImporter):
            async def _resource_rows(self, _client, _resource):
                yield {}

            async def _save_batch(self, _batch):
                return 1, 0

        messages = []

        async def progress(message):
            messages.append(message)

        importer = Importer(None, Imports(), client=object())
        with patch("app.services.itbi_importer.PAGE_SIZE", 1):
            await importer._import_resource(
                None, {"id": "history", "name": "history"}, date(2020, 1, 1), progress=progress
            )

        self.assertEqual(len(messages), 1)
        self.assertIn("1", messages[0])

    async def test_full_valuation_accepts_mongo_decimals_and_serialized_comparables(self):
        class Cursor:
            def __init__(self, rows):
                self.rows = rows

            def sort(self, *_args):
                return self

            def limit(self, _limit):
                return self

            def __aiter__(self):
                async def iterate():
                    for row in self.rows:
                        yield row
                return iterate()

        class Transactions:
            def __init__(self, rows):
                self.rows = rows

            def find(self, query, *_args):
                rows = self.rows
                if "normalized_neighborhood" in query:
                    neighborhood_query = query["normalized_neighborhood"]
                    if isinstance(neighborhood_query, dict):
                        allowed = neighborhood_query.get("$in", [])
                        rows = [row for row in rows if row.get("normalized_neighborhood") in allowed]
                    else:
                        rows = [row for row in rows if row.get("normalized_neighborhood") == neighborhood_query]
                if "property_category" in query:
                    rows = [row for row in rows if row.get("property_category") == query["property_category"]]
                return Cursor(rows)

        now = datetime.now()
        rows = [{
            "fingerprint": f"row-{index}", "transaction_date": now - timedelta(days=index * 10),
            "declared_value": Decimal128(str(300000 + index * 20000)),
            "comparison_area": Decimal128("60"), "property_category": "apartamento",
            "normalized_neighborhood": "CENTRO", "neighborhood": "Centro", "usage_zone": "ZCBH",
        } for index in range(5)]
        subject = {
            "city": "Belo Horizonte", "uf": "MG", "neighborhood": "Centro",
            "normalized_neighborhood": "CENTRO", "property_type": "Apartamento",
            "property_category": "apartamento", "private_area": Decimal("60"),
        }

        result = await MarketValuationService(Transactions(rows), None, None).analyze(subject)

        self.assertEqual(result["statistics"]["count"], 5)
        self.assertIsNotNone(result["statistics"]["mean_price_per_sqm"])
        self.assertIsNotNone(result["estimated_value"]["by_median"])

    async def test_market_value_is_calculated_with_a_single_valid_local_comparable(self):
        class Cursor:
            def __init__(self, rows): self.rows = rows
            def sort(self, *_args): return self
            def limit(self, _limit): return self
            def __aiter__(self):
                async def iterate():
                    for row in self.rows: yield row
                return iterate()

        class Transactions:
            def __init__(self, rows): self.rows = rows
            def find(self, query, *_args):
                rows = self.rows
                if "normalized_neighborhood" in query:
                    neighborhood_query = query["normalized_neighborhood"]
                    if isinstance(neighborhood_query, dict):
                        allowed = neighborhood_query.get("$in", [])
                        rows = [row for row in rows if row.get("normalized_neighborhood") in allowed]
                    else:
                        rows = [row for row in rows if row.get("normalized_neighborhood") == neighborhood_query]
                return Cursor(rows)

        row = {"fingerprint": "single", "transaction_date": datetime.now() - timedelta(days=20),
               "declared_value": Decimal128("200000"), "comparison_area": Decimal128("40"),
               "property_category": "apartamento", "normalized_neighborhood": "CENTRO",
               "neighborhood": "Centro", "address": "Rua A, 1"}
        subject = {"city": "Belo Horizonte", "uf": "MG", "neighborhood": "Centro",
                   "normalized_neighborhood": "CENTRO", "property_type": "Apartamento",
                   "property_category": "apartamento", "private_area": Decimal("40")}

        result = await MarketValuationService(Transactions([row]), None, None).analyze(subject)

        self.assertEqual(result["primary_geographic_group"], "same_neighborhood")
        self.assertEqual(result["statistics"]["count"], 1)
        self.assertEqual(result["confidence"]["level"], "baixa")
        self.assertEqual(result["estimated_value"]["weighted"], "200000")

    async def test_progressive_area_band_keeps_same_neighborhood_candidates(self):
        class Cursor:
            def __init__(self, rows): self.rows = rows
            def sort(self, *_args): return self
            def limit(self, _limit): return self
            def __aiter__(self):
                async def iterate():
                    for row in self.rows: yield row
                return iterate()

        class Transactions:
            def __init__(self, rows): self.rows = rows
            def find(self, query, *_args):
                return Cursor([row for row in self.rows if row.get("normalized_neighborhood") == query.get("normalized_neighborhood") or "property_category" in query])

        now = datetime.now()
        rows = [{
            "fingerprint": f"nearby-area-{index}", "transaction_date": now - timedelta(days=index),
            "declared_value": Decimal128("500000"), "comparison_area": Decimal128("125"),
            "property_category": "apartamento", "normalized_neighborhood": "CORAÇÃO EUCARÍSTICO",
            "neighborhood": "Coração Eucarístico", "address": f"Rua A, {index + 1}",
        } for index in range(5)]
        subject = {"city": "Belo Horizonte", "uf": "MG", "neighborhood": "Coração Eucarístico",
                   "normalized_neighborhood": "CORAÇÃO EUCARÍSTICO", "property_type": "Apartamento",
                   "property_category": "apartamento", "private_area": Decimal("100")}

        result = await MarketValuationService(Transactions(rows), None, None).analyze(subject)

        self.assertEqual(result["primary_geographic_group"], "same_neighborhood")
        self.assertEqual(result["criteria"]["area_tolerance_percent"], 30)
        self.assertEqual(result["statistics"]["count"], 5)

    async def test_transactions_outside_subject_regional_group_are_excluded(self):
        class Cursor:
            def __init__(self, rows): self.rows = rows
            def sort(self, *_args): return self
            def limit(self, _limit): return self
            def __aiter__(self):
                async def iterate():
                    for row in self.rows: yield row
                return iterate()

        class Transactions:
            def __init__(self, rows): self.rows = rows
            def find(self, query, *_args):
                rows = self.rows
                if "normalized_neighborhood" in query:
                    neighborhood_query = query["normalized_neighborhood"]
                    if isinstance(neighborhood_query, dict):
                        allowed = neighborhood_query.get("$in", [])
                        rows = [row for row in rows if row.get("normalized_neighborhood") in allowed]
                    else:
                        rows = [row for row in rows if row.get("normalized_neighborhood") == neighborhood_query]
                return Cursor(rows)

        now = datetime.now()
        rows = [{
            "fingerprint": f"far-{index}", "transaction_date": now - timedelta(days=index),
            "declared_value": Decimal128("500000"), "comparison_area": Decimal128("60"),
            "property_category": "apartamento", "normalized_neighborhood": "OUTRO BAIRRO",
            "neighborhood": "Outro bairro", "usage_zone": "ZCBH", "address": f"Rua B, {index + 1}",
        } for index in range(5)]
        subject = {"city": "Belo Horizonte", "uf": "MG", "neighborhood": "Centro",
                   "normalized_neighborhood": "CENTRO", "property_type": "Apartamento",
                   "property_category": "apartamento", "private_area": Decimal("60")}

        result = await MarketValuationService(Transactions(rows), None, None).analyze(subject)

        self.assertIsNone(result["primary_geographic_group"])
        self.assertIsNone(result["estimated_value"]["weighted"])
        self.assertEqual(result["criteria"]["geographic_groups"]["city_reference"]["count"], 0)
        self.assertEqual(result["criteria"]["regional_code"], "CS1")


if __name__ == "__main__":
    unittest.main()
