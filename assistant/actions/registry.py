"""The allowlist: the fixed list of things the assistant can do.

Every action is one Python function registered with @action. The AI can only
ask for an action by its name. A name that is not in REGISTRY is refused by
the safety gate, so the AI can never run a command it invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


class ActionError(Exception):
    """An action could not be done. The message is told to the user."""


@dataclass
class ActionResult:
    ok: bool
    message: str                 # short summary in plain English
    data: object = None          # details the brain can use in its reply
    speak: str | None = None     # a ready reply (camera answers); skips rephrasing
    # The same message as one complete Hindi sentence. An action that gives
    # this says: "my message can be spoken as it is". The assistant then
    # answers at once, in English or Hindi, without asking the AI to word it.
    hi: str | None = None
    ui: dict | None = None       # a hint for the app, for example {"screen": "camera"}


@dataclass
class Action:
    name: str
    group: str
    description: str             # what the AI is told about this action
    params: dict                 # JSON-schema properties
    required: list[str]
    func: Callable
    describe: Callable[[dict], str]          # "close the app Chrome"
    confirm: bool | Callable[[dict], bool] = False   # always ask "yes or no" first
    confirm_free: bool = False   # also ask when a free AI model chose the action
    sensitive: bool = False      # also check face or PIN before running
    external: bool = False       # the result holds text from outside (web, camera, files)
    # True when the action changes nothing (it only looks something up). Such
    # an action runs even when the command was not heard clearly.
    readonly: bool | Callable[[dict], bool] = False
    prepare: Callable | None = None          # turn loose input into exact values

    def schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                name: {k: v for k, v in spec.items() if k != "multiline"}
                for name, spec in self.params.items()
                if not name.startswith("_")      # values filled in by the app, not the AI
            },
            "required": self.required,
            "additionalProperties": False,
        }

    def tool(self) -> dict:
        """The form handed to the AI services."""
        return {"name": self.name, "description": self.description, "parameters": self.schema()}

    def needs_confirm(self, args: dict) -> bool:
        return self.confirm(args) if callable(self.confirm) else bool(self.confirm)

    def changes_nothing(self, args: dict) -> bool:
        return self.readonly(args) if callable(self.readonly) else bool(self.readonly)


REGISTRY: dict[str, Action] = {}


def action(name: str, group: str, description: str, params: dict | None = None,
           required: list[str] | None = None, describe: Callable[[dict], str] | None = None,
           **options):
    """Register a function as an allowed action."""

    def wrap(func: Callable) -> Callable:
        REGISTRY[name] = Action(
            name=name, group=group, description=description,
            params=params or {}, required=required or [], func=func,
            describe=describe or (lambda args: name.replace("_", " ")),
            **options,
        )
        return func

    return wrap


def validate_args(act: Action, args) -> dict:
    """Check the AI's input against the action's schema. Returns clean values.

    Anything unexpected is refused: unknown fields, wrong types, values out of
    range, control characters and over-long text.
    """
    if not isinstance(args, dict):
        raise ActionError("The action input was not valid")
    unknown = (set(args) - set(act.params)) | {name for name in args if name.startswith("_")}
    if unknown:
        raise ActionError(f"Unexpected input: {', '.join(sorted(unknown))}")
    missing = [name for name in act.required if args.get(name) in (None, "")]
    if missing:
        raise ActionError(f"Missing: {', '.join(missing)}")

    clean: dict = {}
    for name, value in args.items():
        if value is None:
            continue
        spec = act.params[name]
        kind = spec.get("type", "string")
        if kind == "string":
            if not isinstance(value, str):
                raise ActionError(f"{name} must be text")
            value = value.strip()
            if len(value) > spec.get("maxLength", 300):
                raise ActionError(f"{name} is too long")
            allowed_controls = "\n\t" if spec.get("multiline") else ""
            if any(ord(ch) < 32 and ch not in allowed_controls for ch in value):
                raise ActionError(f"{name} has characters that are not allowed")
            if "enum" in spec:
                matches = [option for option in spec["enum"] if option.lower() == value.lower()]
                if not matches:
                    raise ActionError(f"{name} must be one of: {', '.join(spec['enum'])}")
                value = matches[0]
        elif kind in ("integer", "number"):
            if isinstance(value, str) and value.strip().lstrip("-").replace(".", "", 1).isdigit():
                value = float(value)          # free models sometimes send "50"
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ActionError(f"{name} must be a number")
            if kind == "integer":
                if float(value) != int(value):
                    raise ActionError(f"{name} must be a whole number")
                value = int(value)
            if "minimum" in spec and value < spec["minimum"]:
                raise ActionError(f"{name} must be at least {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ActionError(f"{name} must be at most {spec['maximum']}")
        elif kind == "boolean":
            if isinstance(value, str) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            if not isinstance(value, bool):
                raise ActionError(f"{name} must be true or false")
        clean[name] = value
    return clean
