"""Registro explícito de las entidades editoriales y administrativas."""

from app.infrastructure.database.models.admin_user import AdminUserModel
from app.infrastructure.database.models.canvas_block import CanvasBlockModel
from app.infrastructure.database.models.delivery import DeliveryDestination, DeliveryOperation
from app.infrastructure.database.models.document import DocumentModel
from app.infrastructure.database.models.media import MediaAsset, MediaReference
from app.infrastructure.database.models.review_report import ReviewReportModel
from app.infrastructure.database.models.review_request import ReviewIdempotencyModel, ReviewRequestModel
from app.infrastructure.database.models.template import TemplateModel

__all__ = [
    "AdminUserModel",
    "TemplateModel",
    "DocumentModel",
    "CanvasBlockModel",
    "ReviewReportModel",
    "ReviewRequestModel",
    "ReviewIdempotencyModel",
    "DeliveryDestination",
    "DeliveryOperation",
    "MediaAsset",
    "MediaReference",
]
