"""Relational SQLAlchemy models for B2B entities, provenance, scoring, and async jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, utc_now


class Company(Base):
    """Normalized B2B company record with explicit demo/live origin flag."""

    __tablename__ = "companies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    domain: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True, index=True)
    country: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    location_display: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    industry: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    sub_industry: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    employee_min: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    employee_max: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    employee_range_label: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    business_model: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    data_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="demo")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    demo_label: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default="DEMO_CORPUS")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    people: Mapped[list["Person"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    evidence_records: Mapped[list["Evidence"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    signals: Mapped[list["Signal"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    scores: Mapped[list["Score"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    enrichment_units: Mapped[list["EnrichmentUnit"]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )


class Person(Base):
    """Normalized decision-maker or executive linked to a company."""

    __tablename__ = "people"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    role_title: Mapped[str] = mapped_column(String(160), nullable=False)
    role_category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    seniority: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    email_status: Mapped[str] = mapped_column(String(64), nullable=False, default="not_available")
    source_identifier: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_decision_maker: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    company: Mapped["Company"] = relationship(back_populates="people")
    evidence_records: Mapped[list["Evidence"]] = relationship(back_populates="person")


class Evidence(Base):
    """Traceable source observation supporting or contesting a claim on an entity."""

    __tablename__ = "evidence"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("people.id", ondelete="SET NULL"), nullable=True, index=True
    )
    claim_field: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    observed_value: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    source_url_or_id: Mapped[str] = mapped_column(String(500), nullable=False)
    source_name: Mapped[str] = mapped_column(String(160), nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    supporting_excerpt: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    conflict_group: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    company: Mapped["Company"] = relationship(back_populates="evidence_records")
    person: Mapped[Optional["Person"]] = relationship(back_populates="evidence_records")
    signals: Mapped[list["Signal"]] = relationship(back_populates="evidence")

    __table_args__ = (
        Index("ix_evidence_company_claim", "company_id", "claim_field"),
    )


class Signal(Base):
    """Observed or derived GTM signal with polarity, strength, freshness, and reliability."""

    __tablename__ = "signals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("evidence.id", ondelete="SET NULL"), nullable=True, index=True
    )
    signal_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    polarity: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    strength: Mapped[float] = mapped_column(Float, nullable=False)
    freshness_days: Mapped[int] = mapped_column(Integer, nullable=False)
    source_reliability: Mapped[float] = mapped_column(Float, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    company: Mapped["Company"] = relationship(back_populates="signals")
    evidence: Mapped[Optional["Evidence"]] = relationship(back_populates="signals")


class ResearchJob(Base):
    """Persistent research request, structured plan, execution state, and result IDs."""

    __tablename__ = "research_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plan_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    clarification_questions_json: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    result_company_ids_json: Mapped[Optional[list[str]]] = mapped_column(JSON, nullable=True)
    summary_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    estimated_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    steps: Mapped[list["ResearchStep"]] = relationship(
        back_populates="research_job", cascade="all, delete-orphan", order_by="ResearchStep.step_order"
    )
    scores: Mapped[list["Score"]] = relationship(
        back_populates="research_job", cascade="all, delete-orphan"
    )


class ResearchStep(Base):
    """Step-level execution audit log for a bounded ResearchJob."""

    __tablename__ = "research_steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    research_job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("research_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    operation_name: Mapped[str] = mapped_column(String(64), nullable=False)
    input_summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    output_summary_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error_category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    research_job: Mapped["ResearchJob"] = relationship(back_populates="steps")


class Score(Base):
    """Deterministic ICP-fit score separated from raw observed company facts."""

    __tablename__ = "scores"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    research_job_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("research_jobs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    score_type: Mapped[str] = mapped_column(String(64), nullable=False, default="icp_fit")
    total_score: Mapped[float] = mapped_column(Float, nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    factor_breakdown_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)
    weights_json: Mapped[dict[str, float]] = mapped_column(JSON, nullable=False)
    evidence_refs_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    company: Mapped["Company"] = relationship(back_populates="scores")
    research_job: Mapped[Optional["ResearchJob"]] = relationship(back_populates="scores")


class EnrichmentJob(Base):
    """Asynchronous batch enrichment job with cost preview and confirmation state."""

    __tablename__ = "enrichment_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    research_job_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("research_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    operation_name: Mapped[str] = mapped_column(String(64), nullable=False)
    column_label: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    total_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_usage_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    units: Mapped[list["EnrichmentUnit"]] = relationship(
        back_populates="enrichment_job", cascade="all, delete-orphan"
    )


class EnrichmentUnit(Base):
    """Per-company enrichment cell task enabling independent retry without rerunning completed cells."""

    __tablename__ = "enrichment_units"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    enrichment_job_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("enrichment_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    company_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_data_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error_category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    enrichment_job: Mapped["EnrichmentJob"] = relationship(back_populates="units")
    company: Mapped["Company"] = relationship(back_populates="enrichment_units")

    __table_args__ = (
        UniqueConstraint("enrichment_job_id", "company_id", name="uq_enrichment_job_company"),
    )
