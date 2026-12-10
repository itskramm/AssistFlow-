"""Server-controlled announcements for verified users and administrators."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from google.cloud import firestore
from pydantic import BaseModel, Field

from app.api.auth import admin_only, user_or_admin

router = APIRouter(prefix="/api", tags=["announcements"])


class AnnouncementInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=2000)
    status: str = Field(pattern="^(draft|published)$")


class AnnouncementStatus(BaseModel):
    status: str = Field(pattern="^(draft|published)$")


def _row(snapshot):
    data = snapshot.to_dict() or {}
    return {"id": snapshot.id, "title": data.get("title"), "body": data.get("body"),
            "status": data.get("status"), "created_at": data.get("created_at"),
            "published_at": data.get("published_at")}


@router.get("/announcements")
def published_announcements(request: Request, identity: dict = Depends(user_or_admin)):
    db = request.state.firestore
    docs = db.collection("announcements").where("status", "==", "published").order_by(
        "published_at", direction=firestore.Query.DESCENDING).limit(20).stream()
    return {"items": [_row(doc) for doc in docs]}


@router.get("/admin/announcements")
def admin_announcements(request: Request, page_token: str | None = None,
                        identity: dict = Depends(admin_only)):
    db = request.state.firestore
    query = db.collection("announcements").order_by("created_at", direction=firestore.Query.DESCENDING).limit(25)
    if page_token:
        cursor = db.collection("announcements").document(page_token).get()
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    docs = list(query.stream())
    return {"items": [_row(doc) for doc in docs], "next_page_token": docs[-1].id if len(docs) == 25 else None}


@router.post("/admin/announcements", status_code=201)
def create_announcement(body: AnnouncementInput, request: Request,
                        identity: dict = Depends(admin_only)):
    if not body.title.strip() or not body.body.strip():
        raise HTTPException(status_code=422, detail="Title and body are required")
    db = request.state.firestore
    now = datetime.now(timezone.utc)
    ref = db.collection("announcements").document()
    batch = db.batch()
    batch.set(ref, {"title": body.title.strip(), "body": body.body.strip(), "status": body.status,
                    "author_uid": identity["uid"], "created_at": now, "updated_at": now,
                    "published_at": now if body.status == "published" else None})
    batch.set(db.collection("audit_logs").document(), {
        "actor_uid": identity["uid"], "actor_role": identity["role"], "action": "announcement.created",
        "target_resource": f"announcements/{ref.id}", "timestamp": now, "outcome": "success",
        "request_id": getattr(request.state, "request_id", ""), "metadata": {"status": body.status},
    })
    batch.commit()
    return {"id": ref.id, "status": body.status}


@router.patch("/admin/announcements/{announcement_id}/status")
def change_announcement_status(announcement_id: str, body: AnnouncementStatus, request: Request,
                               identity: dict = Depends(admin_only)):
    db = request.state.firestore
    ref = db.collection("announcements").document(announcement_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="Announcement not found")
    now = datetime.now(timezone.utc)
    batch = db.batch()
    batch.update(ref, {"status": body.status, "updated_at": now,
                       "published_at": now if body.status == "published" else None})
    batch.set(db.collection("audit_logs").document(), {
        "actor_uid": identity["uid"], "actor_role": identity["role"], "action": "announcement.status_changed",
        "target_resource": f"announcements/{ref.id}", "timestamp": now, "outcome": "success",
        "request_id": getattr(request.state, "request_id", ""), "metadata": {"status": body.status},
    })
    batch.commit()
    return {"id": ref.id, "status": body.status}
