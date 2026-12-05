"""Consulta administrativa del catálogo controlado."""

from fastapi import APIRouter, Depends

from app.api.dependencies.auth import get_current_admin
from app.domain.projects import PROJECTS
from app.schemas.project import ProjectListResponse, ProjectResponse


router = APIRouter(
    prefix="/projects",
    tags=["projects"],
    dependencies=[Depends(get_current_admin)],
    responses={401: {"description": "Bearer ausente o inválido"},
               403: {"description": "Cuenta inactiva"},
               503: {"description": "Autenticación no disponible"}},
)


@router.get("", response_model=ProjectListResponse)
def list_projects() -> ProjectListResponse:
    """Lista los proyectos y los tipos de contenido que admiten."""
    return ProjectListResponse(items=[
        ProjectResponse(
            site_key=site_key,
            name=project.name,
            allowed_content_types=project.allowed_content_types,
            proposed_public_path=project.proposed_public_path,
        )
        for site_key, project in PROJECTS.items()
    ])
