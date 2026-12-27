"""
POST /transcribe with a file the user already sent.

A session or an unscoped key gets the job of this project back, updated by the request:
tags are added, and the default format, the webhook and the removal of the original
follow the latest request.

A scoped key (spec 0028) creates and reads, so it never changes a job that exists. It
gets back a job it can read and that already has everything it asks for, untouched.
When there is none, a new job is created.
"""

from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from api.iam_deps.key_scope import request_key_scope
from api.repeated_files import same_file_jobs
from api.tag_routes import add_tags_to_existing_job
from shared import transcription_jobs
from shared.error_catalog import render
from shared.job_source import purge_requested, reusable_for
from shared.models import Job, Project


@dataclass(frozen=True)
class Asked:
    """What a request may change on the job that answers it, already validated"""
    output_format: str
    tags: List[str] = field(default_factory=list)
    purge_source: bool = False
    callback_url: Optional[str] = None


@dataclass(frozen=True)
class Repeat:
    job: Optional[Job]             # the job that answers the request; None = create one
    note: Optional[str] = None     # for a new job: the file was processed before
    purge_source: bool = False     # still to apply to `job`
    callback_url: Optional[str] = None


def already_has(job: Job, asked: Asked, stored_format: Optional[str]) -> bool:
    """
    Whether answering `asked` with `job` would leave the job as it is. `stored_format`
    is the job's default result format; None (unknown) counts as different.
    """
    return bool(
        stored_format == asked.output_format
        and set(asked.tags) <= set(job.tags)
        and (not asked.callback_url or asked.callback_url == job.callback_url)
        and (purge_requested(job) if asked.purge_source else reusable_for(job, False))
    )


def find_unchanged(db: Session, redis_client, user_id: str, checksum: str, location,
                   profile_hash: str, asked: Asked) -> Tuple[Optional[Job], Optional[str]]:
    """`find_duplicate_job` for a scoped key: every candidate, only those it can read"""
    if not transcription_jobs.marker_available(db):
        return None, None  # no job can be read, so none can be named
    jobs = same_file_jobs(db, user_id, checksum, profile_hash).filter(
        transcription_jobs.transcription_jobs_clause())
    here = jobs.filter(Job.project_id == location.project_id).order_by(Job.created_at.desc()).all()
    for job in here:
        if already_has(job, asked, redis_client.get_job_output_format(str(job.id))):
            return job, None
    if here:
        gone = not any(reusable_for(job, asked.purge_source) for job in here)
        return None, render("REPROCESS_ORIGINAL_GONE", job_id=here[0].id) if gone else None
    other = jobs.filter(or_(Job.project_id != location.project_id, Job.project_id.is_(None))).first()
    if other is None:
        return None, None
    project = db.get(Project, other.project_id) if other.project_id else None
    return None, render("REPROCESS_OTHER_PROJECT", job_id=other.id, target=location.project_name,
                        project=project.name if project is not None else render("NO_PROJECT"))


def resolve(request, db: Session, redis_client, find_duplicate: Callable, *, user_id: str, checksum: str,
            location, profile_hash: str, asked: Asked) -> Repeat:
    """The job that answers a repeated file, with the request applied to it when it may be"""
    if request_key_scope(request) is not None:
        return Repeat(*find_unchanged(db, redis_client, user_id, checksum, location, profile_hash, asked))
    job, note = find_duplicate(db, user_id, checksum, location, transcription_profile_hash=profile_hash,
                               purge_source=asked.purge_source)
    if job is not None:
        add_tags_to_existing_job(db, job, asked.tags)
        # The latest request decides the default result format of the reused job
        redis_client.set_job_output_format(str(job.id), asked.output_format)
    return Repeat(job, note, asked.purge_source, asked.callback_url)
