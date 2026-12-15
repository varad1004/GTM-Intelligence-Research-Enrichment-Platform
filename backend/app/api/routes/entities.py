"""Entity-level evidence provenance and deterministic score endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.api import EntityEvidenceResponse, EntityScoreResponse
from app.services.research_first_pass import get_entity_evidence
from app.services.scoring_service import get_company_score_response

router = APIRouter(prefix="/entities", tags=["entities"])


@router.get(
    "/{entity_id}/evidence",
    response_model=EntityEvidenceResponse,
    summary="Get evidence and provenance for an entity",
)
def read_entity_evidence(entity_id: str, db: Session = Depends(get_db)) -> EntityEvidenceResponse:
    """Return traceable evidence, conflicts, and staleness indicators for a company or person."""
    return get_entity_evidence(db, entity_id)


@router.get(
    "/{entity_id}/score",
    response_model=EntityScoreResponse,
    summary="Get deterministic ICP score breakdown",
)
def read_entity_score(entity_id: str, db: Session = Depends(get_db)) -> EntityScoreResponse:
    """Return deterministic ICP score, factor breakdown, weights, and evidence references."""
    return get_company_score_response(db, entity_id)
