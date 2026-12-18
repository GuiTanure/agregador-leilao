"""Read and filter the official Caixa CSV files stored locally."""

import csv
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BRAZIL_UFS = (
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
)


CSV_DIR = Path(__file__).resolve().parents[3] / "csv_caixa"
SAO_PAULO = timezone(timedelta(hours=-3), name="America/Sao_Paulo")
UF_NAMES = {
    "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
    "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo",
    "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais", "MS": "Mato Grosso do Sul",
    "MT": "Mato Grosso", "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco",
    "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
    "RO": "Rondônia", "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina",
    "SE": "Sergipe", "SP": "São Paulo", "TO": "Tocantins",
}
HEADER_ALIASES = {
    "n do imovel": "id", "no do imovel": "id", "numero do imovel": "id",
    "uf": "uf", "cidade": "cidade", "bairro": "bairro", "endereco": "endereco",
    "preco": "preco", "valor de avaliacao": "avaliacao", "avaliacao": "avaliacao",
    "desconto": "desconto", "financiamento": "financiamento", "descricao": "descricao",
    "modalidade de venda": "modalidade", "modalidade": "modalidade",
    "link de acesso": "link", "link": "link",
}


def _plain(value: str | None) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(char for char in value if not unicodedata.combining(char))


def _label(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _plain(value).lower()).strip()


def _slug(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _plain(value).lower()).strip("-")


def _number(value: str | None) -> float | None:
    text = str(value or "").strip().replace("R$", "").replace(" ", "")
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _description_number(description: str, pattern: str) -> float | None:
    match = re.search(pattern, _plain(description).lower())
    if not match:
        return None
    return _number(match.group(1))


def _read_file(path: Path) -> tuple[list[dict], str | None]:
    text = path.read_bytes().decode("cp1252", errors="replace")
    rows = list(csv.reader(text.splitlines(), delimiter=";"))
    header_index = next((
        index for index, row in enumerate(rows[:20])
        if {"uf", "cidade", "preco"}.issubset({_label(cell) for cell in row})
    ), None)
    if header_index is None:
        raise ValueError(f"Cabeçalho CSV da Caixa não reconhecido: {path.name}")

    columns = [HEADER_ALIASES.get(_label(cell)) for cell in rows[header_index]]
    records = []
    generated_date = None
    for row in rows[:header_index]:
        labels = [_label(cell) for cell in row]
        if "data de geracao" in labels:
            index = labels.index("data de geracao")
            if index + 1 < len(row):
                raw_date = row[index + 1].strip()
                try:
                    generated_date = datetime.strptime(raw_date, "%d/%m/%Y").date().isoformat()
                except ValueError:
                    pass
            break

    for values in rows[header_index + 1:]:
        if not values or not any(cell.strip() for cell in values):
            continue
        raw = {
            key: values[index].strip()
            for index, key in enumerate(columns)
            if key and index < len(values)
        }
        official_url = raw.get("link") or ""
        parsed_id = parse_qs(urlparse(official_url).query).get("hdnimovel", [None])[0]
        property_id = parsed_id or raw.get("id")
        if not property_id or not property_id.isdigit():
            continue

        description = raw.get("descricao") or ""
        type_name = description.split(",", 1)[0].strip() or None
        normalized_description = _plain(description).lower()
        private_area = _description_number(
            description, r"([\d.,]+)\s+de\s+area privativa"
        )
        total_area = _description_number(
            description, r"([\d.,]+)\s+de\s+area total"
        )
        land_area = _description_number(
            description, r"([\d.,]+)\s+de\s+area do terreno"
        )
        bedrooms_match = re.search(r"(\d+)\s*(?:qto(?:\(s\))?|quartos?)", normalized_description)
        parking_match = re.search(r"(\d+)\s*vaga(?:\(s\)|s)?", normalized_description)
        price = _number(raw.get("preco"))
        appraisal = _number(raw.get("avaliacao"))
        city = raw.get("cidade") or ""
        state = (raw.get("uf") or path.stem.rsplit("_", 1)[-1]).upper()
        modality = raw.get("modalidade") or ""
        financing = _label(raw.get("financiamento")) in {"sim", "1", "true", "aceita"}

        records.append({
            "id": property_id,
            "tipo": type_name,
            "tipoSlug": _slug(type_name),
            "uf": state,
            "cidade": city.title(),
            "cidadeSlug": _slug(city),
            "ibge": None,
            "bairro": raw.get("bairro"),
            "endereco": raw.get("endereco"),
            "preco": price,
            "avaliacao": appraisal,
            "desconto": _number(raw.get("desconto")),
            "financiamento": financing,
            "areaTotal": total_area if total_area and total_area > 0 else None,
            "areaPrivativa": private_area if private_area and private_area > 0 else None,
            "areaTerreno": land_area if land_area and land_area > 0 else None,
            "precoM2": round(price / private_area) if price and private_area and private_area > 0 else None,
            "quartos": int(bedrooms_match.group(1)) if bedrooms_match else None,
            "vagas": int(parking_match.group(1)) if parking_match else None,
            "modalidade": modality,
            "modalidadeSlug": _slug(modality),
            "descricao": description,
            "url": official_url,
            "linkOficial": official_url,
        })
    return records, generated_date


def _csv_files(uf: str | None = None) -> list[Path]:
    if uf:
        candidate = CSV_DIR / f"Lista_imoveis_{uf.upper()}.csv"
        return [candidate] if candidate.is_file() else []
    return sorted(CSV_DIR.glob("Lista_imoveis_*.csv"))


def csv_states() -> dict:
    states = []
    for uf in BRAZIL_UFS:
        path = CSV_DIR / f"Lista_imoveis_{uf}.csv"
        if not path.is_file():
            states.append({"uf": uf, "nome": UF_NAMES.get(uf, uf), "total": 0, "cidades": 0})
            continue
        try:
            records, _ = _read_file(path)
        except (OSError, ValueError):
            continue
        states.append({
            "uf": uf,
            "nome": UF_NAMES.get(uf, uf),
            "total": len(records),
            "cidades": len({item["cidadeSlug"] for item in records}),
        })
    return {"ufs": states}


def csv_file_status() -> dict:
    today = datetime.now(SAO_PAULO).date()
    states = {}
    for uf in BRAZIL_UFS:
        path = CSV_DIR / f"Lista_imoveis_{uf}.csv"
        try:
            modified = datetime.fromtimestamp(path.stat().st_mtime, SAO_PAULO).date()
        except FileNotFoundError:
            modified = None
        states[uf] = {
            "exists": modified is not None,
            "modified_date": modified.isoformat() if modified else None,
            "is_current": modified is not None and modified >= today,
        }
    return {"today": today.isoformat(), "ufs": states}


def csv_cities(uf: str) -> dict:
    cities: dict[str, dict] = {}
    for path in _csv_files(uf):
        records, _ = _read_file(path)
        for item in records:
            city = cities.setdefault(item["cidadeSlug"], {
                "slug": item["cidadeSlug"], "nome": item["cidade"], "total": 0,
            })
            city["total"] += 1
    return {"uf": uf.upper(), "total": len(cities), "cidades": sorted(
        cities.values(), key=lambda city: _plain(city["nome"]).lower(),
    )}


def csv_neighborhoods(uf: str, city: str) -> dict:
    neighborhoods: dict[str, dict] = {}
    city_filter = _slug(city)
    for path in _csv_files(uf):
        records, _ = _read_file(path)
        for item in records:
            name = str(item.get("bairro") or "").strip()
            slug = _slug(name)
            if item["cidadeSlug"] != city_filter or not name or not slug:
                continue
            neighborhood = neighborhoods.setdefault(slug, {"slug": slug, "nome": name, "total": 0})
            neighborhood["total"] += 1
    return {"uf": uf.upper(), "cidade": city_filter, "total": len(neighborhoods), "bairros": sorted(
        neighborhoods.values(), key=lambda neighborhood: _plain(neighborhood["nome"]).lower(),
    )}


def search_csv_properties(
    *, uf: str | None, cidade: str | None, tipo: str | None, modalidade: str | None,
    preco_min: float | None, preco_max: float | None, quartos: int | None,
    vagas: int | None, desconto_min: float | None, financiamento: str | None,
    ordem: str | None, pagina: int, limite: int,
) -> dict:
    records: list[dict] = []
    generated_dates = []
    for path in _csv_files(uf):
        rows, generated_date = _read_file(path)
        records.extend(rows)
        if generated_date:
            generated_dates.append(generated_date)

    if cidade:
        city_filter = _slug(cidade)
        records = [item for item in records if item["cidadeSlug"] == city_filter]
    if tipo:
        type_filter = _slug(tipo)
        records = [item for item in records if item["tipoSlug"] == type_filter]
    if modalidade:
        modality_filter = _slug(modalidade)
        records = [
            item for item in records
            if item["modalidadeSlug"] == modality_filter
            or item["modalidadeSlug"].startswith(f"{modality_filter}-")
        ]
    if preco_min is not None:
        records = [item for item in records if item["preco"] is not None and item["preco"] >= preco_min]
    if preco_max is not None:
        records = [item for item in records if item["preco"] is not None and item["preco"] <= preco_max]
    if quartos is not None:
        records = [item for item in records if item["quartos"] is not None and item["quartos"] >= quartos]
    if vagas is not None:
        records = [item for item in records if item["vagas"] is not None and item["vagas"] >= vagas]
    if desconto_min is not None:
        records = [item for item in records if item["desconto"] is not None and item["desconto"] >= desconto_min]
    if financiamento in {"1", "true", "sim"}:
        records = [item for item in records if item["financiamento"]]

    sort_key = {
        "preco-menor": lambda item: item["preco"] if item["preco"] is not None else float("inf"),
        "preco-maior": lambda item: -(item["preco"] or 0),
        "desconto": lambda item: -(item["desconto"] or 0),
        "area-maior": lambda item: -(item["areaPrivativa"] or 0),
        "m2-menor": lambda item: item["precoM2"] if item["precoM2"] is not None else float("inf"),
    }.get(ordem or "")
    if sort_key:
        records.sort(key=sort_key)

    total = len(records)
    start = (pagina - 1) * limite
    response = {
        "total": total,
        "pagina": pagina,
        "limite": limite,
        "filtros": {
            "uf": (uf or "").upper(), "cidade": cidade or "", "tipo": tipo or "",
            "modalidade": modalidade or "", "precoMin": preco_min or 0,
            "precoMax": preco_max or 0, "quartos": quartos or 0, "vagas": vagas or 0,
            "descontoMin": desconto_min or 0, "financiamento": financiamento in {"1", "true", "sim"},
            "ordem": ordem or "relevancia",
        },
        "resultados": records[start:start + limite],
    }
    if generated_dates:
        response["listaGeradaEm"] = max(generated_dates)
    return response
