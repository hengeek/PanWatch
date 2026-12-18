"""HTTP endpoints for AI-assisted screenshot imports of real positions."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from src.modules.portfolio import import_service
from src.platform.persistence.database import get_db
from src.web.errors import api_error

router = APIRouter()


def _translate_error(error: import_service.ImportServiceError):
    raise api_error(error.status_code, error.code, error.message) from error


@router.get("/portfolio/import/models")
def list_import_models(db: Session = Depends(get_db)):
    return import_service.list_import_models(db)


@router.post("/portfolio/import/preview")
async def preview_position_import(account_id: int, body: import_service.PreviewRequest, db: Session = Depends(get_db)):
    try:
        return await import_service.preview_position_import(account_id, body, db)
    except import_service.ImportServiceError as error:
        _translate_error(error)


@router.get("/portfolio/import/position-snapshot")
def get_position_snapshot(account_id: int, stock_id: int, db: Session = Depends(get_db)):
    try:
        return import_service.get_position_snapshot(account_id, stock_id, db)
    except import_service.ImportServiceError as error:
        _translate_error(error)


@router.post("/portfolio/import/apply")
def apply_position_import(body: import_service.ApplyRequest, db: Session = Depends(get_db)):
    try:
        return import_service.apply_position_import(body, db)
    except import_service.ImportServiceError as error:
        _translate_error(error)
