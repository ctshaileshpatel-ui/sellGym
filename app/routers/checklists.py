"""Role-adaptive Workspace, Checklists (Pending/Received), Templates & WhatsApp links API."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.crm_presets import DEFAULT_INDUSTRY, INDUSTRY_PRESETS, get_preset, list_presets_summary
from app.database import get_db
from app.models import AppSetting, ClientChecklist, ClientChecklistItem, Lead, User
from app.time import utcnow

router = APIRouter(prefix="/api/crm", tags=["crm-checklists"])

ITEM_STATUSES = frozenset({"pending", "received", "waived"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _setting_key(user_id: int) -> str:
    return f"crm_industry_{user_id}"


def _clean_date(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if not _ISO_DATE_RE.fullmatch(s):
        raise HTTPException(400, "due_date must be YYYY-MM-DD")
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid calendar date: {s}") from exc
    return s


def _digits_only_phone(phone: Optional[str]) -> str:
    return re.sub(r"[^0-9]", "", phone or "")


def _build_reminder_message(lead: Lead, checklist: ClientChecklist, pending_labels: list[str]) -> str:
    name = (lead.name or lead.company or lead.email or "there").split(" ")[0]
    due = checklist.due_date or "soon"
    if pending_labels:
        bullets = ", ".join(pending_labels)
        return f"Hi {name}, quick reminder for {checklist.title} (due {due}). Still pending: {bullets}. Please reply once sent. Thanks!"
    return f"Hi {name}, thank you — all items for {checklist.title} have been received!"


def _build_email_reminder_body(lead: Lead, checklist: ClientChecklist, pending_labels: list[str]) -> dict[str, str]:
    name = lead.name or lead.company or lead.email
    due = checklist.due_date or "upcoming deadline"
    bullet_lines = "\n".join(f"- {lbl}" for lbl in pending_labels) if pending_labels else "- (No pending items)"
    subject = f"Reminder: {len(pending_labels)} pending item(s) for {checklist.title}" if pending_labels else f"Received: {checklist.title}"
    body = (
        f"Hi {name},\n\n"
        f"Just following up on {checklist.title} (target date: {due}). We are still waiting on:\n\n"
        f"{bullet_lines}\n\n"
        f"Please reply to this email once sent so we can update your checklist.\n\n"
        f"Best regards,"
    )
    return {"subject": subject, "body": body}


def _serialize_checklist(
    checklist: ClientChecklist,
    items: list[ClientChecklistItem],
    lead: Optional[Lead],
    today: dt.date,
) -> dict[str, Any]:
    pending_labels = [it.label for it in items if it.status == "pending"]
    received_count = sum(1 for it in items if it.status == "received")
    waived_count = sum(1 for it in items if it.status == "waived")
    pending_count = len(pending_labels)

    days_left: Optional[int] = None
    overdue = False
    if checklist.due_date:
        try:
            days_left = (dt.date.fromisoformat(checklist.due_date) - today).days
            overdue = days_left < 0 and pending_count > 0
        except ValueError:
            days_left = None

    wa_url: Optional[str] = None
    msg_text = ""
    email_tpl = {"subject": "", "body": ""}
    if lead is not None:
        msg_text = _build_reminder_message(lead, checklist, pending_labels)
        email_tpl = _build_email_reminder_body(lead, checklist, pending_labels)
        digits = _digits_only_phone(lead.phone)
        if digits:
            wa_url = f"https://wa.me/{digits}?text={quote(msg_text)}"

    return {
        "id": checklist.id,
        "lead_id": checklist.lead_id,
        "client_name": (lead.name if lead else "") or (lead.email if lead else ""),
        "client_email": lead.email if lead else "",
        "client_company": (lead.company if lead else "") or "",
        "client_phone": (lead.phone if lead else "") or "",
        "title": checklist.title,
        "category": checklist.category or "",
        "due_date": checklist.due_date,
        "days_left": days_left,
        "overdue": overdue,
        "status": checklist.status,
        "notes": checklist.notes or "",
        "total_items": len(items),
        "pending_count": pending_count,
        "received_count": received_count,
        "waived_count": waived_count,
        "whatsapp_url": wa_url,
        "reminder_text": msg_text,
        "email_reminder": email_tpl,
        "items": [
            {
                "id": it.id,
                "label": it.label,
                "status": it.status,
                "received_at": it.received_at.isoformat() + "Z" if it.received_at else None,
                "sort_order": it.sort_order,
            }
            for it in items
        ],
        "created_at": checklist.created_at.isoformat() + "Z" if checklist.created_at else None,
        "updated_at": checklist.updated_at.isoformat() + "Z" if checklist.updated_at else None,
    }


async def _get_user_industry_key(db: AsyncSession, user_id: int) -> str:
    row = (
        await db.execute(select(AppSetting).where(AppSetting.key == _setting_key(user_id)))
    ).scalar_one_or_none()
    if row and row.value in INDUSTRY_PRESETS:
        return row.value
    return DEFAULT_INDUSTRY


class WorkspaceIndustryPatch(BaseModel):
    industry: str


class ChecklistCreatePayload(BaseModel):
    lead_id: int
    title: Optional[str] = Field(default=None, max_length=200)
    category: Optional[str] = Field(default=None, max_length=64)
    due_date: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    preset_key: Optional[str] = None
    items: list[str] = Field(default_factory=list)


class ChecklistPatchPayload(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    category: Optional[str] = Field(default=None, max_length=64)
    due_date: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=2000)


class ChecklistItemCreatePayload(BaseModel):
    label: str = Field(..., min_length=1, max_length=255)


class ChecklistItemPatchPayload(BaseModel):
    label: Optional[str] = Field(default=None, min_length=1, max_length=255)
    status: Optional[str] = None


# ---------------------------------------------------------------------------
# Workspace Industry Role & Templates
# ---------------------------------------------------------------------------

@router.get("/workspace")
async def get_crm_workspace(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sk = _setting_key(user.id)
    row = (await db.execute(select(AppSetting).where(AppSetting.key == sk))).scalar_one_or_none()
    chosen = bool(row and row.value and row.value in INDUSTRY_PRESETS)
    key = row.value if chosen else DEFAULT_INDUSTRY
    return {
        "industry": key,
        "industry_chosen": chosen,
        "preset": get_preset(key),
        "available_industries": list_presets_summary(),
    }


@router.put("/workspace")
async def set_crm_workspace(
    payload: WorkspaceIndustryPatch,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key = (payload.industry or "").strip().lower()
    if key not in INDUSTRY_PRESETS:
        raise HTTPException(400, f"Invalid industry '{payload.industry}'")
    sk = _setting_key(user.id)
    row = (await db.execute(select(AppSetting).where(AppSetting.key == sk))).scalar_one_or_none()
    if row is None:
        db.add(AppSetting(key=sk, value=key))
    else:
        row.value = key
    await db.commit()
    return {
        "industry": key,
        "industry_chosen": True,
        "preset": get_preset(key),
        "available_industries": list_presets_summary(),
    }


@router.get("/templates")
async def list_crm_templates(
    industry: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key = (industry or "").strip().lower()
    if not key or key not in INDUSTRY_PRESETS:
        key = await _get_user_industry_key(db, user.id)
    preset = get_preset(key)
    return {
        "industry": key,
        "templates": preset["templates"],
        "starter_checklists": preset["starter_checklists"],
    }


# ---------------------------------------------------------------------------
# Checklists CRUD (Pending / Received / Waived)
# ---------------------------------------------------------------------------

@router.get("/checklists")
async def list_checklists(
    lead_id: Optional[int] = None,
    status: Optional[str] = None,
    overdue_only: bool = False,
    q: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(ClientChecklist).where(ClientChecklist.owner_id == user.id)
    if lead_id is not None:
        stmt = stmt.where(ClientChecklist.lead_id == lead_id)
    if status and status.strip().lower() in ("open", "completed"):
        stmt = stmt.where(ClientChecklist.status == status.strip().lower())
    checklists = (
        await db.execute(stmt.order_by(ClientChecklist.due_date.asc(), ClientChecklist.id.desc()))
    ).scalars().all()

    if not checklists:
        return {
            "summary": {"total": 0, "open": 0, "completed": 0, "overdue": 0, "pending_items": 0},
            "items": [],
        }

    cc_ids = [c.id for c in checklists]
    lead_ids = list({c.lead_id for c in checklists})

    item_rows = (
        await db.execute(
            select(ClientChecklistItem)
            .where(ClientChecklistItem.owner_id == user.id, ClientChecklistItem.checklist_id.in_(cc_ids))
            .order_by(ClientChecklistItem.sort_order.asc(), ClientChecklistItem.id.asc())
        )
    ).scalars().all()
    items_by_cc: dict[int, list[ClientChecklistItem]] = {}
    for it in item_rows:
        items_by_cc.setdefault(it.checklist_id, []).append(it)

    leads_map = {
        l.id: l
        for l in (
            await db.execute(select(Lead).where(Lead.owner_id == user.id, Lead.id.in_(lead_ids)))
        ).scalars().all()
    }

    today = dt.date.today()
    q_low = (q or "").strip().lower()
    out: list[dict[str, Any]] = []
    for c in checklists:
        ser = _serialize_checklist(c, items_by_cc.get(c.id, []), leads_map.get(c.lead_id), today)
        if overdue_only and not ser["overdue"]:
            continue
        if q_low:
            blob = " ".join([ser["title"], ser["client_name"], ser["client_company"], ser["client_email"], ser["category"]]).lower()
            if q_low not in blob:
                continue
        out.append(ser)

    summary = {
        "total": len(out),
        "open": sum(1 for r in out if r["status"] == "open"),
        "completed": sum(1 for r in out if r["status"] == "completed"),
        "overdue": sum(1 for r in out if r["overdue"]),
        "pending_items": sum(r["pending_count"] for r in out),
    }
    return {"summary": summary, "items": out}


@router.post("/checklists", status_code=201)
async def create_checklist(
    payload: ChecklistCreatePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lead = (await db.execute(select(Lead).where(Lead.id == payload.lead_id))).scalar_one_or_none()
    ensure_owner(lead, user, "Client not found")

    title = (payload.title or "").strip()
    category = (payload.category or "").strip() or None
    item_labels = [s.strip()[:255] for s in payload.items if str(s or "").strip()]

    # Optionally hydrate from starter checklist preset
    if payload.preset_key:
        found = None
        for preset in INDUSTRY_PRESETS.values():
            for sc in preset["starter_checklists"]:
                if sc["key"] == payload.preset_key:
                    found = sc
                    break
            if found:
                break
        if found is None:
            raise HTTPException(400, f"Unknown starter checklist preset '{payload.preset_key}'")
        if not title:
            title = found["title"]
        if not category:
            category = found["category"]
        if not item_labels:
            item_labels = list(found["items"])

    if not title:
        raise HTTPException(400, "Checklist title is required")

    due_date = _clean_date(payload.due_date)
    cc = ClientChecklist(
        owner_id=user.id,
        lead_id=lead.id,
        title=title[:200],
        category=category[:64] if category else None,
        due_date=due_date,
        status="open",
        notes=(payload.notes or "").strip() or None,
    )
    db.add(cc)
    await db.flush()

    created_items: list[ClientChecklistItem] = []
    for idx, lbl in enumerate(item_labels):
        it = ClientChecklistItem(
            owner_id=user.id,
            checklist_id=cc.id,
            label=lbl,
            status="pending",
            sort_order=idx,
        )
        db.add(it)
        created_items.append(it)
    await db.commit()
    await db.refresh(cc)
    return _serialize_checklist(cc, created_items, lead, dt.date.today())


@router.patch("/checklists/{checklist_id}")
async def update_checklist(
    checklist_id: int,
    payload: ChecklistPatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cc = (
        await db.execute(
            select(ClientChecklist).where(ClientChecklist.id == checklist_id, ClientChecklist.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if cc is None:
        raise HTTPException(404, "Checklist not found")

    if payload.title is not None:
        t = payload.title.strip()
        if not t:
            raise HTTPException(400, "Title cannot be empty")
        cc.title = t[:200]
    if payload.category is not None:
        cc.category = payload.category.strip()[:64] or None
    if payload.due_date is not None:
        cc.due_date = _clean_date(payload.due_date)
    if payload.notes is not None:
        cc.notes = payload.notes.strip() or None
    if payload.status is not None:
        st = payload.status.strip().lower()
        if st not in ("open", "completed"):
            raise HTTPException(400, "status must be 'open' or 'completed'")
        cc.status = st

    await db.commit()
    items = (
        await db.execute(
            select(ClientChecklistItem)
            .where(ClientChecklistItem.checklist_id == cc.id)
            .order_by(ClientChecklistItem.sort_order.asc(), ClientChecklistItem.id.asc())
        )
    ).scalars().all()
    lead = await db.get(Lead, cc.lead_id)
    return _serialize_checklist(cc, items, lead, dt.date.today())


@router.delete("/checklists/{checklist_id}")
async def delete_checklist(
    checklist_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cc = (
        await db.execute(
            select(ClientChecklist).where(ClientChecklist.id == checklist_id, ClientChecklist.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if cc is None:
        raise HTTPException(404, "Checklist not found")
    await db.delete(cc)
    await db.commit()
    return {"deleted": True, "id": checklist_id}


@router.post("/checklists/{checklist_id}/items", status_code=201)
async def add_checklist_item(
    checklist_id: int,
    payload: ChecklistItemCreatePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cc = (
        await db.execute(
            select(ClientChecklist).where(ClientChecklist.id == checklist_id, ClientChecklist.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if cc is None:
        raise HTTPException(404, "Checklist not found")

    existing = (
        await db.execute(select(ClientChecklistItem).where(ClientChecklistItem.checklist_id == cc.id))
    ).scalars().all()
    it = ClientChecklistItem(
        owner_id=user.id,
        checklist_id=cc.id,
        label=payload.label.strip()[:255],
        status="pending",
        sort_order=len(existing),
    )
    db.add(it)
    cc.status = "open"
    await db.commit()
    await db.refresh(it)
    return {"id": it.id, "label": it.label, "status": it.status, "sort_order": it.sort_order}


@router.patch("/checklists/{checklist_id}/items/{item_id}")
async def update_checklist_item(
    checklist_id: int,
    item_id: int,
    payload: ChecklistItemPatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cc = (
        await db.execute(
            select(ClientChecklist).where(ClientChecklist.id == checklist_id, ClientChecklist.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if cc is None:
        raise HTTPException(404, "Checklist not found")

    it = (
        await db.execute(
            select(ClientChecklistItem).where(
                ClientChecklistItem.id == item_id,
                ClientChecklistItem.checklist_id == cc.id,
                ClientChecklistItem.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if it is None:
        raise HTTPException(404, "Checklist item not found")

    if payload.label is not None:
        it.label = payload.label.strip()[:255] or it.label
    if payload.status is not None:
        st = payload.status.strip().lower()
        if st not in ITEM_STATUSES:
            raise HTTPException(400, f"Invalid item status '{payload.status}'")
        it.status = st
        it.received_at = utcnow() if st == "received" else None

    await db.flush()
    all_items = (
        await db.execute(
            select(ClientChecklistItem)
            .where(ClientChecklistItem.checklist_id == cc.id)
            .order_by(ClientChecklistItem.sort_order.asc(), ClientChecklistItem.id.asc())
        )
    ).scalars().all()
    # Auto-update parent status based on remaining pending items
    cc.status = "completed" if all_items and all(x.status != "pending" for x in all_items) else "open"
    await db.commit()

    lead = await db.get(Lead, cc.lead_id)
    return _serialize_checklist(cc, all_items, lead, dt.date.today())


@router.delete("/checklists/{checklist_id}/items/{item_id}")
async def delete_checklist_item(
    checklist_id: int,
    item_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = (
        await db.execute(
            select(ClientChecklistItem).where(
                ClientChecklistItem.id == item_id,
                ClientChecklistItem.checklist_id == checklist_id,
                ClientChecklistItem.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if it is None:
        raise HTTPException(404, "Checklist item not found")
    await db.delete(it)
    await db.commit()
    return {"deleted": True, "id": item_id}
