"""The dashboard's /api/notes: the person's Notes.

Every route, reading included, needs the dashboard's per-launch secret
(``dashboard_auth``): a Note holds the person's exact words, secrets
included, and only they change it. Agents read its redacted copy through
search.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import person_notes as notes

router = APIRouter(prefix='/api/notes')


async def _body(request: Request, *allowed: str) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise notes.NoteError('A JSON object is required') from None
    if not isinstance(body, dict):
        raise notes.NoteError('A JSON object is required')
    if unknown := set(body) - set(allowed):
        raise notes.NoteError(f'Unknown fields: {", ".join(sorted(unknown))}')
    return body


async def _answer(work, *args, **options):
    """Run ``work`` off the event loop and turn its refusals into statuses."""
    try:
        return await asyncio.to_thread(work, *args, **options)
    except notes.NotFound:
        return JSONResponse({'error': 'This note does not exist', 'code': 'missing'}, status_code=404)
    except notes.Changed as error:
        return JSONResponse({'error': str(error), 'code': 'changed'}, status_code=409)
    except notes.InTrash as error:
        return JSONResponse({'error': str(error), 'code': 'trashed'}, status_code=400)
    except notes.Stopped as error:
        return JSONResponse({'error': str(error), 'code': 'stopped'}, status_code=409)
    except notes.ModelUnavailable as error:
        return JSONResponse({'error': str(error), 'code': 'model'}, status_code=503)
    except ValueError as error:
        return JSONResponse({'error': str(error)}, status_code=400)


def _refused(error: Exception) -> JSONResponse:
    return JSONResponse({'error': str(error)}, status_code=400)


@router.get('')
async def list_notes(view: str = 'active', query: str = '', project: str = '', limit: int = 50, offset: int = 0,
                     workspace: str | None = None):
    def work():
        return {**notes.list_notes(workspace, view=view, query=query, project=project, limit=limit, offset=offset),
                'model': notes.model_installed(), 'trash_days': notes.TRASH_DAYS}
    return await _answer(work)


@router.post('')
async def create(request: Request, workspace: str | None = None):
    try:
        body = await _body(request, 'id', 'title', 'body', 'project')
    except notes.NoteError as error:
        return _refused(error)
    return await _answer(notes.create, body.get('body', ''), body.get('title', ''), project=body.get('project') or None,
                         note_id=body.get('id'), workspace=workspace)


@router.get('/{note_id}')
async def get(note_id: str, workspace: str | None = None):
    return await _answer(notes.get, note_id, workspace)


@router.patch('/{note_id}')
async def update(note_id: str, request: Request, workspace: str | None = None):
    """Save the title or text (with the ``revision`` they were written on;
    ``done`` when the person left the note, ``keep`` to keep the text this
    replaces as a version), or pick its project."""
    try:
        body = await _body(request, 'title', 'body', 'revision', 'done', 'keep', 'project')
        if 'project' in body and len(body) > 1:
            raise notes.NoteError('Change the project on its own')
    except notes.NoteError as error:
        return _refused(error)
    if 'project' in body:
        return await _answer(notes.pick_project, note_id, body['project'], workspace)
    return await _answer(notes.update, note_id, revision=body.get('revision'), title=body.get('title'),
                         body=body.get('body'), done=body.get('done') is True, keep=body.get('keep') is True,
                         workspace=workspace)


@router.delete('/{note_id}')
async def delete(note_id: str, forever: bool = False, workspace: str | None = None):
    """Into the Trash, or, for a note already there, ``forever``."""
    if not forever:
        return await _answer(notes.trash, note_id, workspace)

    def work():
        notes.remove(note_id, workspace)
        return {'removed': note_id}
    return await _answer(work)


@router.post('/{note_id}/restore')
async def restore(note_id: str, workspace: str | None = None):
    return await _answer(notes.restore, note_id, workspace)


@router.post('/{note_id}/move')
async def decide_move(note_id: str, request: Request, workspace: str | None = None):
    """Take (``accept``) or decline a suggested project, or undo a move;
    ``project`` is the one the person was shown."""
    try:
        body = await _body(request, 'accept', 'project')
        if type(body.get('accept')) is not bool:
            raise notes.NoteError('accept must be true or false')
    except notes.NoteError as error:
        return _refused(error)
    return await _answer(notes.decide_move, note_id, body['accept'], workspace, project=body.get('project'))


@router.post('/{note_id}/summarize')
async def summarize(note_id: str, workspace: str | None = None):
    return await _answer(notes.summarize, note_id, workspace)


@router.post('/{note_id}/tidy')
async def tidy(note_id: str, request: Request, workspace: str | None = None):
    try:
        body = await _body(request, 'revision')
    except notes.NoteError as error:
        return _refused(error)
    return await _answer(notes.tidy, note_id, revision=body.get('revision'), workspace=workspace)


@router.post('/{note_id}/tidy/stop')
async def stop_tidying(note_id: str, workspace: str | None = None):
    """The request that tidies answers ``stopped``; closing it would not
    reach the server's code."""
    def work():
        return {'stopping': notes.stop_tidying(note_id, workspace)}
    return await _answer(work)


@router.get('/{note_id}/versions')
async def versions(note_id: str, workspace: str | None = None):
    def work():
        return {'versions': notes.versions(note_id, workspace), 'kept': notes.VERSIONS}
    return await _answer(work)


@router.post('/{note_id}/versions/{number}/restore')
async def restore_version(note_id: str, number: int, request: Request, workspace: str | None = None):
    try:
        body = await _body(request, 'revision')
    except notes.NoteError as error:
        return _refused(error)
    return await _answer(notes.restore_version, note_id, number, revision=body.get('revision'), workspace=workspace)
