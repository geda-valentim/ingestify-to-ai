"""
The upload location of a scoped API key (spec 0028): only what already exists.

Any other caller gets a project or folder created when the name is new
(api/projects_api.py). A scoped key only creates jobs.
"""

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from api.deps import LocationError, folder_not_found_detail, project_not_found_detail
from api.iam_deps.key_scope import request_key_scope
from api.projects_api import UploadPlan
from shared.projects import find_folder, validate_name


def only_existing_for_scoped_key(db: Session, request, plan: UploadPlan) -> UploadPlan:
    """
    The plan unchanged, or with its folder found, so that nothing is left to create.
    Runs before the upload is stored.

    Raises:
        LocationError 404: the request names a project or folder that does not exist.
        LocationError 422: only UPLOAD_FALLBACK_PROJECT names a project, and the
            user has none by that name. The request named nothing to be "not found".
        LocationError 503: database error.
    """
    if request_key_scope(request) is None:
        return plan
    if plan.project is None:
        if plan.source == "fallback":
            raise LocationError(422, "PROJECT_REQUIRED")
        raise LocationError(404, "PROJECT_NOT_FOUND", project_not_found_detail())
    if plan.folder is None and plan.parsed.folder_name:
        try:
            plan.folder = find_folder(db, plan.project.id, validate_name(plan.parsed.folder_name, "folder")[1])
        except (OperationalError, InterfaceError):
            db.rollback()
            raise LocationError(503, "DATABASE_UNAVAILABLE") from None
        if plan.folder is None:
            raise LocationError(404, "FOLDER_NOT_FOUND", folder_not_found_detail())
        db.rollback()  # reading only: no transaction stays open during the upload
    return plan
