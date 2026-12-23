"""HTTP API and static files for the web app."""
import asyncio
import json
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .core import Core, UserError
from .notify import is_push_endpoint
from .schedule import ClassSpec, next_class_today

WEB = Path(__file__).parent.parent / "web"
COOKIE = "session"
SESSION_SECONDS = 60 * 24 * 3600
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; "
                               "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SignIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    invite: str = Field("", max_length=200)
    accept_terms: bool = False


class Token(BaseModel):
    token: str = Field(max_length=100)


class ClassForm(BaseModel):
    name: str = Field(max_length=200)
    days: list[str] = Field(max_length=7)
    start: str = Field(max_length=5)
    end: str = Field(max_length=5)
    platform: Literal["LMS", "NIMA"] = "LMS"
    url: str = Field("", max_length=300)
    enabled: bool = True

    def spec(self, class_id: int = 0) -> ClassSpec:
        return ClassSpec(self.name, tuple(self.days), self.start, self.end,
                         self.platform, self.url, self.enabled, class_id)


class Automation(BaseModel):
    on: bool


class Reminder(BaseModel):
    minutes: int


class Candidate(BaseModel):
    password: str = Field(max_length=256)


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class Subscription(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: PushKeys


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=1000)


def describe(spec: ClassSpec | None) -> dict | None:
    if spec is None:
        return None
    return {"id": spec.id, "name": spec.name, "days": spec.days, "start": spec.start, "end": spec.end,
            "platform": spec.platform, "url": spec.url, "enabled": spec.enabled}


def snapshot(core: Core, user_id: int) -> dict:
    user, runtime = core.store.user(user_id), core.runtimes[user_id]
    classes, now = core.store.classes(user_id), core.clock()
    return {
        "user": {"username": user["username"], "credentials_ok": bool(user["credentials_ok"]),
                 "automation": bool(user["automation"]), "reminder": user["reminder"],
                 "admin": bool(user["admin"])},
        "now": now.isoformat(),
        "status": {"state": runtime.state, "class": describe(runtime.spec), "since": runtime.since,
                   "viewable": runtime.page is not None},
        "next": describe(next_class_today([c for c in classes if c.enabled], now)),
        "classes": [describe(c) for c in classes],
        "events": core.store.events(user_id),
        "telegram": {"bot": core.bot_username, "linked": bool(core.store.chats(user_id))},
        "push_key": core.notifier.public_key,
    }


def create_app(core: Core, lifespan=None) -> FastAPI:
    app = FastAPI(title="Class runner", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        # Browsers cannot send this header across sites without permission, which stops forged requests.
        if request.method not in ("GET", "HEAD") and request.headers.get("x-requested-with") != "class-runner":
            return JSONResponse({"detail": "درخواست نامعتبر است."}, 403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        # Private data must never be cached. Page files are revalidated so updates arrive.
        private = request.url.path.startswith("/api/")
        response.headers["Cache-Control"] = "no-store" if private else "no-cache"
        return response

    @app.exception_handler(UserError)
    async def explain(_: Request, error: UserError):
        return JSONResponse({"detail": str(error)}, 400)

    # async keeps this on the event loop thread, the only one that may use the database.
    async def signed_in(request: Request) -> int:
        user_id = core.store.token_user(request.cookies.get(COOKIE, ""), "web")
        if user_id is None:
            raise HTTPException(401, "دوباره وارد شوید.")
        return user_id

    User = Annotated[int, Depends(signed_in)]

    def start_session(response: Response, user_id: int) -> dict:
        response.set_cookie(COOKIE, core.store.issue_token(user_id, "web", SESSION_SECONDS), SESSION_SECONDS,
                            httponly=True, secure=core.config.secure, samesite="lax")
        return snapshot(core, user_id)

    @app.post("/api/login")
    async def login(form: SignIn, request: Request, response: Response):
        if not form.accept_terms and not core.store.user_named(form.username.strip()):
            raise UserError("برای شروع، شرایط استفاده را بپذیرید.")
        source = request.client.host if request.client else "unknown"
        return start_session(response, await core.authenticate(form.username, form.password, form.invite, source))

    @app.post("/api/login/link")
    async def login_with_link(form: Token, response: Response):
        user_id = core.store.spend_token(form.token, "login")
        if user_id is None:
            raise UserError("این لینک ورود باطل شده است. از بات یک لینک تازه بگیرید.")
        return start_session(response, user_id)

    @app.post("/api/logout")
    async def logout(request: Request, response: Response):
        core.store.revoke_token(request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE)
        return {}

    @app.get("/api/state")
    async def state(user: User):
        return snapshot(core, user)

    @app.get("/api/stream")
    async def stream(request: Request, user: User):
        token = request.cookies.get(COOKIE, "")

        async def updates():
            with core.listen(user) as changed:
                while core.store.token_user(token, "web") == user:
                    changed.clear()
                    yield f"data: {json.dumps(snapshot(core, user), ensure_ascii=False)}\n\n"
                    try:
                        await asyncio.wait_for(changed.wait(), 25)
                    except TimeoutError:
                        pass
        return StreamingResponse(updates(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/api/classes")
    async def add_class(form: ClassForm, user: User):
        class_id = core.save_class(user, form.spec())
        await core.tick(user)
        return {"id": class_id}

    @app.put("/api/classes/{class_id}")
    async def edit_class(class_id: int, form: ClassForm, user: User):
        core.save_class(user, form.spec(class_id))
        await core.tick(user)
        return {}

    @app.delete("/api/classes/{class_id}")
    async def remove_class(class_id: int, user: User):
        core.delete_class(user, class_id)
        await core.tick(user)
        return {}

    @app.post("/api/discover")
    async def discover(user: User):
        core.discover(user)
        return {}

    @app.post("/api/discover/cancel")
    async def cancel_discovery(user: User):
        if core.runtimes[user].state == "discovering":
            await core.stop(user, "")
        return {}

    @app.post("/api/join")
    async def join(user: User):
        return describe(await core.join_now(user))

    @app.post("/api/leave")
    async def leave(user: User):
        await core.leave(user)
        return {}

    @app.post("/api/link")
    async def personal_link(user: User):
        spec, link = await core.personal_link(user)
        return {"name": spec.name, "url": link}

    @app.get("/api/screen")
    async def screen(user: User):
        picture = await core.screenshot(user)
        if picture is None:
            raise HTTPException(404)
        return Response(picture, media_type="image/jpeg")

    @app.put("/api/automation")
    async def automation(form: Automation, user: User):
        await core.set_automation(user, form.on)
        return {}

    @app.put("/api/reminder")
    async def reminder(form: Reminder, user: User):
        core.set_reminder(user, form.minutes)
        return {}

    @app.post("/api/push")
    async def subscribe(form: Subscription, user: User):
        if not is_push_endpoint(form.endpoint):
            raise UserError("سرویس اعلان این مرورگر پشتیبانی نمی‌شود.")
        if len(core.store.push_targets(user)) >= 10:
            raise UserError("اعلان روی ده دستگاه روشن است. آن را روی یکی خاموش کنید.")
        core.store.add_push(user, form.model_dump())
        return {}

    @app.post("/api/push/remove")
    async def unsubscribe(form: Endpoint, user: User):
        core.store.remove_push(form.endpoint, user)
        return {}

    @app.post("/api/telegram")
    async def telegram(user: User):
        if not core.bot_username:
            raise UserError("بات تلگرام روی این سرور فعال نیست.")
        token = core.store.issue_token(user, "telegram", 600)
        return {"url": f"https://t.me/{core.bot_username}?start={token}"}

    @app.get("/api/admin")
    async def admin(user: User):
        return core.storage_report(user)

    @app.post("/api/admin/accounts/{account_id}/compare")
    async def compare(account_id: int, form: Candidate, user: User):
        return {"same": core.password_matches(user, account_id, form.password)}

    @app.delete("/api/account")
    async def delete_account(user: User, response: Response):
        await core.delete_account(user)
        response.delete_cookie(COOKIE)
        return {}

    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app
