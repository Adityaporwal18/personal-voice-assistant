"""Actions: camera (describe, read text, identify) and screen (explain)."""

from __future__ import annotations

from .registry import ActionResult, action

QUESTION = {"question": {
    "type": "string", "maxLength": 300,
    "description": "What the user wants to know, in their own words and language"}}


def _look(ctx, mode: str, question: str | None) -> ActionResult:
    """Get a photo, ask the AI about it, and return the answer ready to speak."""
    from .. import vision

    source = ctx.source
    if source.image:
        jpeg = vision.prepare_image(source.image)          # a photo sent by the phone
    elif source.local:
        if ctx.core.camera is None:
            from ..vision.camera import Camera

            ctx.core.camera = Camera()
        jpeg = ctx.core.camera.capture()                   # the laptop camera
    else:
        # A phone asked without a photo: open its camera screen instead.
        return ActionResult(
            False, "A photo is needed. The camera screen is now open on the phone, so the "
                   "user can take one there.",
            ui={"screen": "camera", "mode": mode, "question": question or ""})
    answer = vision.ask_about_image(ctx.core, jpeg, question or "", mode, source, ctx.on_text)
    return ActionResult(True, answer, speak=answer)


@action("camera_describe", "Camera",
        "Look through the camera and describe what is there. Use for questions such as "
        "'what do you see?' or 'yeh kya hai?' about something in front of the camera.",
        params=QUESTION, describe=lambda a: "look through the camera", external=True, readonly=True)
def camera_describe(ctx, question: str | None = None) -> ActionResult:
    return _look(ctx, "describe", question)


@action("camera_read_text", "Camera",
        "Read text that is held up to the camera, such as a page, a label or a sign.",
        params=QUESTION, describe=lambda a: "read text through the camera", external=True, readonly=True)
def camera_read_text(ctx, question: str | None = None) -> ActionResult:
    return _look(ctx, "read", question)


@action("camera_identify", "Camera",
        "Identify one object that is held up to the camera.",
        params=QUESTION, describe=lambda a: "identify an object with the camera", external=True, readonly=True)
def camera_identify(ctx, question: str | None = None) -> ActionResult:
    return _look(ctx, "identify", question)


@action("screen_explain", "Screen",
        "Take a picture of the laptop screen and explain what is on it, such as an error "
        "message or a page. Use for 'what does this error say?' or 'yeh error kya bol raha hai?'.",
        params=QUESTION, describe=lambda a: "look at the laptop screen", external=True, readonly=True)
def screen_explain(ctx, question: str | None = None) -> ActionResult:
    from .. import vision
    from ..vision.screen import capture_screen

    jpeg = capture_screen()
    # Which app and window this is helps to explain it. (This AI call has no
    # tools, so text in a window title cannot start an action.)
    front, title = ctx.core.screen.app(), ctx.core.screen.title()
    about = question or ""
    if front:
        note = f"(The app in front is {front}" + (f', window "{title}"' if title else "") + ".)"
        about = f"{about}\n{note}".strip()
    answer = vision.ask_about_image(ctx.core, jpeg, about, "screen", ctx.source,
                                    ctx.on_text, lang=vision.answer_lang(
                                        ctx.core, question or "", ctx.source.device))
    return ActionResult(True, answer, speak=answer)
