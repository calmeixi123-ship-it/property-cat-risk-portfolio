"""Table definitions for exposure inputs and model results."""

from __future__ import annotations

from datetime import date
from sqlalchemy import Date, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """ORM base class."""


class Peril(Base):
    """Peril."""

    __tablename__ = "peril"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    peril_code: Mapped[str] = mapped_column(String(2), nullable=False, unique=True)
    peril_name: Mapped[str] = mapped_column(String(20), nullable=False)


class Zone(Base):
    """Accumulation zone (a simplified CRESTA zone)."""

    __tablename__ = "zone"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    state: Mapped[str] = mapped_column(String(2), nullable=False)
    center_lat: Mapped[float] = mapped_column(Float, nullable=False)
    center_lon: Mapped[float] = mapped_column(Float, nullable=False)
    hazard_tier: Mapped[str] = mapped_column(String(4), nullable=False)


class ConstructionClass(Base):
    """Construction class (ISO fire class style)."""

    __tablename__ = "construction_class"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(8), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(40), nullable=False)


class OccupancyClass(Base):
    """Occupancy."""

    __tablename__ = "occupancy_class"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(8), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(40), nullable=False)


class Program(Base):
    """Program the MGA runs for its carriers."""

    __tablename__ = "program"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    program_code: Mapped[str] = mapped_column(String(4), nullable=False, unique=True)
    program_name: Mapped[str] = mapped_column(String(60), nullable=False)


class Broker(Base):
    """Distribution channel and source of exposure data."""

    __tablename__ = "broker"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broker_name: Mapped[str] = mapped_column(String(60), nullable=False)
    feed_type: Mapped[str] = mapped_column(String(20), nullable=False)


class Account(Base):
    """Insured business."""

    __tablename__ = "account"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    program_id: Mapped[int] = mapped_column(ForeignKey("program.id"), nullable=False)
    broker_id: Mapped[int] = mapped_column(ForeignKey("broker.id"), nullable=False)


class Policy(Base):
    """In-force policy, one per account."""

    __tablename__ = "policy"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), nullable=False, unique=True)
    inception_date: Mapped[date] = mapped_column(Date, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    deductible_pct: Mapped[float] = mapped_column(Float, nullable=False)
    limit_pct: Mapped[float] = mapped_column(Float, nullable=False)
    annual_premium: Mapped[float] = mapped_column(Float, nullable=False)


class Location(Base):
    """Risk location, stored as received (duplicates and gaps included)."""

    __tablename__ = "location"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("policy.id"), nullable=False)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id"), nullable=False)
    occupancy_id: Mapped[int] = mapped_column(ForeignKey("occupancy_class.id"), nullable=False)
    construction_id: Mapped[int] = mapped_column(ForeignKey("construction_class.id"), nullable=False)
    street_address: Mapped[str] = mapped_column(String(120), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geocode_level: Mapped[str] = mapped_column(String(12), nullable=False)
    year_built: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stories: Mapped[int] = mapped_column(Integer, nullable=False)
    floor_area_sqft: Mapped[int] = mapped_column(Integer, nullable=False)
    building_value: Mapped[float] = mapped_column(Float, nullable=False)
    contents_value: Mapped[float] = mapped_column(Float, nullable=False)
    bi_value: Mapped[float] = mapped_column(Float, nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    received_date: Mapped[date] = mapped_column(Date, nullable=False)


class LocationInspection(Base):
    """Field inspection results, for a subset of locations."""

    __tablename__ = "location_inspection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), nullable=False, unique=True)
    verified_construction_id: Mapped[int] = mapped_column(ForeignKey("construction_class.id"), nullable=False)
    verified_building_value: Mapped[float] = mapped_column(Float, nullable=False)
    inspection_date: Mapped[date] = mapped_column(Date, nullable=False)


class CatEvent(Base):
    """Stochastic event set."""

    __tablename__ = "cat_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    peril_id: Mapped[int] = mapped_column(ForeignKey("peril.id"), nullable=False)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id"), nullable=False)
    event_name: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[float] = mapped_column(Float, nullable=False)
    radius_km: Mapped[float] = mapped_column(Float, nullable=False)
    annual_rate: Mapped[float] = mapped_column(Float, nullable=False)


class ModelAnalysis(Base):
    """One model run (RDM analysis)."""

    __tablename__ = "model_analysis"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_name: Mapped[str] = mapped_column(String(60), nullable=False)
    exposure_version: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    model_version: Mapped[str] = mapped_column(String(30), nullable=False)
    run_date: Mapped[date] = mapped_column(Date, nullable=False)


class LocationAal(Base):
    """Average annual loss by location and peril (ground-up and gross)."""

    __tablename__ = "location_aal"
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), primary_key=True)
    peril_id: Mapped[int] = mapped_column(ForeignKey("peril.id"), primary_key=True)
    modeled_tiv: Mapped[float] = mapped_column(Float, nullable=False)
    aal_ground_up: Mapped[float] = mapped_column(Float, nullable=False)
    aal_gross: Mapped[float] = mapped_column(Float, nullable=False)


class EventLoss(Base):
    """ELT: mean gross loss by event and program."""

    __tablename__ = "event_loss"
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("cat_event.id"), primary_key=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("program.id"), primary_key=True)
    mean_loss_gross: Mapped[float] = mapped_column(Float, nullable=False)


class YearLoss(Base):
    """YLT: portfolio gross loss for each event occurrence in each simulated year."""

    __tablename__ = "year_loss"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), nullable=False)
    sim_year: Mapped[int] = mapped_column(Integer, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("cat_event.id"), nullable=False)
    loss_gross: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (Index("ix_year_loss_analysis_year", "analysis_id", "sim_year"),)


class ReinsuranceLayer(Base):
    """Current cat XoL layers (per event)."""

    __tablename__ = "reinsurance_layer"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    layer_name: Mapped[str] = mapped_column(String(20), nullable=False)
    attachment: Mapped[float] = mapped_column(Float, nullable=False)
    layer_limit: Mapped[float] = mapped_column(Float, nullable=False)
    rate_on_line: Mapped[float] = mapped_column(Float, nullable=False)
