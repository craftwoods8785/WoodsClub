import json
import logging
import os
import hashlib
from datetime import datetime, timezone, timedelta

from sqlalchemy import and_, or_

from database.core import SessionLocal
from database.models import (
    AppNotification, AppNotificationRead, MobileDevice, NotificationAutomationLog,
    PremiumUser, User,
)

log = logging.getLogger("woodsclub.notifications")

FREE_MESSAGES = [
    ("Your WoodsClub journey starts here", "Unlock Premium and access the full WoodsClub experience built for serious communities."),
    ("More power is waiting", "Premium unlocks additional WoodsClub features, tools and community controls. Explore what you can activate."),
    ("Take your WoodsClub experience further", "Ready for more? Premium gives you access to more of the ecosystem beyond the free experience."),
    ("A bigger WoodsClub experience", "Discover the Premium side of WoodsClub and unlock more tools designed for advanced users."),
    ("Unlock what is next", "Premium is available whenever you are ready for the next level of WoodsClub features."),
]

PREMIUM_MESSAGES = [
    ("Your Premium is entering its final days", "Your WoodsClub Premium is ending soon. Check your Premium status so you can keep your unlocked features active."),
    ("Premium renewal reminder", "Your Premium access is getting close to its end date. Keep an eye on your membership status."),
    ("Keep your WoodsClub access active", "Your Premium period is nearly complete. Renew when you are ready to continue using Premium features."),
    ("Premium status update", "Your current Premium access is approaching its end. Review your membership before it expires."),
    ("Your Premium window is closing", "There are only a few days left on your current Premium access. Consider renewing to avoid interruption."),
]

def _now():
    return datetime.now(timezone.utc)

def _premium_active(db, user_id):
    row = db.get(PremiumUser, int(user_id))
    if not row or not row.expires_at:
        return False
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > _now()

def _firebase_app():
    try:
        import firebase_admin
        from firebase_admin import credentials
        if firebase_admin._apps:
            return firebase_admin.get_app()
        raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        if not raw:
            log.warning("FIREBASE_SERVICE_ACCOUNT_JSON is not configured; push notifications are disabled.")
            return None
        cred = credentials.Certificate(json.loads(raw))
        return firebase_admin.initialize_app(cred)
    except Exception:
        log.exception("Firebase initialization failed; push notifications are disabled.")
        return None

def _push(title, message, tokens, data=None):
    if not tokens:
        return 0
    app = _firebase_app()
    if not app:
        return 0
    try:
        from firebase_admin import messaging
        sent = 0
        for start in range(0, len(tokens), 500):
            chunk = tokens[start:start + 500]
            response = messaging.send_each_for_multicast(
                messaging.MulticastMessage(
                    notification=messaging.Notification(title=title, body=message),
                    data={str(k): str(v) for k, v in (data or {}).items()},
                    tokens=chunk,
                ),
                app=app,
            )
            sent += response.success_count
        return sent
    except Exception:
        log.exception("FCM push delivery failed.")
        return 0

def create_notification(title, message, audience="all", category="announcement",
                        created_by=None, action_url=None, user_ids=None, push=True):
    title = (title or "").strip()[:200]
    message = (message or "").strip()[:4000]
    if not title or not message:
        raise ValueError("Notification title and message are required.")

    with SessionLocal() as db:
        row = AppNotification(
            title=title, message=message, audience=audience,
            category=category, created_by=created_by, action_url=action_url,
        )
        db.add(row)
        db.flush()

        target_ids = set(int(x) for x in (user_ids or []))
        if not target_ids:
            users = db.query(User.id).all()
            target_ids = {int(x[0]) for x in users}

        if audience == "premium":
            target_ids = {
                uid for uid in target_ids
                if _premium_active(db, uid)
            }
        elif audience == "free":
            target_ids = {
                uid for uid in target_ids
                if not _premium_active(db, uid)
            }

        tokens = [
            x.fcm_token
            for x in db.query(MobileDevice).filter(
                MobileDevice.active.is_(True),
                MobileDevice.user_id.in_(list(target_ids) or [-1]),
            ).all()
        ]
        db.commit()

    sent = _push(title, message, tokens, {"notification_id": row.id, "category": category}) if push else 0
    return row.id, len(target_ids), sent

def _automation_already_sent(db, user_id, key, day):
    return db.query(NotificationAutomationLog.id).filter(
        NotificationAutomationLog.user_id == int(user_id),
        NotificationAutomationLog.automation_key == key,
        NotificationAutomationLog.run_date == day,
    ).first() is not None

def run_daily_automations():
    now = _now()
    today = now.date()
    day_start = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
    created = 0

    with SessionLocal() as db:
        installed = db.query(MobileDevice.user_id).filter(MobileDevice.active.is_(True)).distinct().all()
        installed_ids = [int(x[0]) for x in installed]

        for uid in installed_ids:
            premium = db.get(PremiumUser, uid)
            expires = None
            if premium and premium.expires_at:
                expires = premium.expires_at
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                else:
                    expires = expires.astimezone(timezone.utc)

            if expires and now < expires <= now + timedelta(days=5):
                days_left = max(1, (expires.date() - today).days)
                key = f"premium_expiry_{days_left}"
                if not _automation_already_sent(db, uid, key, day_start):
                    title, body = PREMIUM_MESSAGES[(today.toordinal() + days_left) % len(PREMIUM_MESSAGES)]
                    row = AppNotification(
                        title=title,
                        message=f"{body} Approximately {days_left} day(s) remain.",
                        audience=f"user:{uid}",
                        category="premium_expiry",
                        created_by=None,
                    )
                    db.add(row)
                    db.flush()
                    db.add(NotificationAutomationLog(
                        user_id=uid, automation_key=key, run_date=day_start
                    ))
                    tokens = [
                        x.fcm_token for x in db.query(MobileDevice).filter(
                            MobileDevice.user_id == uid, MobileDevice.active.is_(True)
                        ).all()
                    ]
                    db.commit()
                    _push(title, f"{body} Approximately {days_left} day(s) remain.", tokens,
                          {"notification_id": row.id, "category": "premium_expiry"})
                    created += 1
                    continue

            if not premium or not expires or expires <= now:
                key = "free_premium_reminder"
                if not _automation_already_sent(db, uid, key, day_start):
                    title, body = FREE_MESSAGES[today.toordinal() % len(FREE_MESSAGES)]
                    row = AppNotification(
                        title=title,
                        message=body,
                        audience=f"user:{uid}",
                        category="premium_offer",
                        created_by=None,
                    )
                    db.add(row)
                    db.flush()
                    db.add(NotificationAutomationLog(
                        user_id=uid, automation_key=key, run_date=day_start
                    ))
                    tokens = [
                        x.fcm_token for x in db.query(MobileDevice).filter(
                            MobileDevice.user_id == uid, MobileDevice.active.is_(True)
                        ).all()
                    ]
                    db.commit()
                    _push(title, body, tokens, {"notification_id": row.id, "category": "premium_offer"})
                    created += 1

    return created
