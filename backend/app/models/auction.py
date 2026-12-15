"""MongoDB document shapes used by the persistence service.

Monetary values are persisted as bson.Decimal128; optional source fields are omitted
when the Caixa page does not provide them.
"""
from typing import Any, Dict, List, Optional, TypedDict
from datetime import datetime


class PropertyDocument(TypedDict, total=False):
    _id: str
    caixa_id: str
    uf: str
    comarca: str
    oficio: str
    inscricao_imobiliaria: str
    property_registration_number: str
    matricula: str
    city: str
    neighborhood: str
    address: str
    description: str
    property_type: str
    bedrooms: int
    parking_spaces: int
    private_area: Any
    total_area: Any
    land_area: Any
    images: List[str]
    data_conflicts: List[Dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class AuctionEventDocument(TypedDict, total=False):
    _id: str
    property_id: str
    source: str
    source_listing_id: str
    modality: str
    status: str
    appraisal_value: Any
    minimum_sale_value: Any
    discount_percentage: Any
    first_seen_at: datetime
    last_seen_at: datetime
    sale_date: datetime
    source_url: str
    created_at: datetime
    updated_at: datetime


class PriceHistoryDocument(TypedDict):
    _id: str
    property_id: str
    auction_event_id: str
    appraisal_value: Any
    minimum_sale_value: Any
    discount_percentage: Any
    observed_at: datetime
    source: str


class RawListingDocument(TypedDict, total=False):
    _id: str
    source: str
    source_listing_id: str
    property_id: str
    auction_event_id: str
    collected_at: datetime
    raw_data: Any
    processing_status: str
    processing_error: Optional[str]
