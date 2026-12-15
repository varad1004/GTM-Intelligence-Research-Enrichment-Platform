"""CSV export endpoint for research results."""

import csv
import io

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.services.research_first_pass import build_company_result_items

router = APIRouter(prefix="/export", tags=["export"])


@router.get("/{research_id}.csv", summary="Export research results as CSV")
def export_research_csv(research_id: str, db: Session = Depends(get_db)) -> StreamingResponse:
    """Stream the current research result set as an RFC-4180 CSV file."""
    _, items = build_company_result_items(db, research_id)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "company_id",
            "company_name",
            "domain",
            "location",
            "country",
            "employee_range",
            "industry",
            "relevant_contact",
            "icp_score",
            "score_formula_version",
            "evidence_status",
            "evidence_count",
            "signal_count",
            "fit_rationale",
            "is_demo",
        ]
    )
    for item in items:
        writer.writerow(
            [
                item.id,
                item.name,
                item.domain,
                item.location,
                item.country,
                item.employee_range,
                item.industry,
                item.relevant_contact,
                item.icp_score if item.icp_score is not None else "Not available",
                item.score_formula_version or "Not available",
                item.evidence_status,
                item.evidence_count,
                len(item.signals),
                item.fit_rationale,
                str(item.is_demo).lower(),
            ]
        )

    buffer.seek(0)
    filename = f"outmate-research-{research_id}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
