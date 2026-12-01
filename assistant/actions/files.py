"""Actions: files (find a file, open a folder, create a note, delete a file)."""

from __future__ import annotations

import re
import time
from pathlib import Path

from ..config import data_dir
from . import laptop
from .registry import ActionError, ActionResult, action

GROUP = "Files"


def notes_dir() -> Path:
    path = data_dir() / "notes"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _describe_file(path: Path) -> dict:
    home = Path.home()
    folder = path.parent
    shown = str(folder.relative_to(home)) if folder.is_relative_to(home) else str(folder)
    return {"name": path.name, "folder": shown or "home folder",
            "changed": time.strftime("%d %b %Y", time.localtime(path.stat().st_mtime))}


@action("find_file", GROUP,
        "Find a file that is stored on this laptop, by its name. Use this for requests such "
        "as 'find my resume' or 'mera resume dhundho'. Set 'open' to true to also open the "
        "best match.",
        params={"name": {"type": "string", "maxLength": 100,
                         "description": "Part of the file name, for example resume"},
                "open": {"type": "boolean"}},
        required=["name"],
        describe=lambda a: f"look for files named {a['name']}",
        external=True, readonly=True)
def find_file(ctx, name: str, open: bool = False) -> ActionResult:
    matches = laptop.find_files(name)
    if not matches:
        # Nothing with exactly that name: look for names that are close to it,
        # in case the name was misheard ("rezume" for "resume").
        matches = laptop.fuzzy_files(name)
    if not matches:
        return ActionResult(True, f"No file with {name} in its name was found.", [])
    if open:
        laptop.open_path(matches[0])
    opened = f" Opened {matches[0].name}." if open else ""
    return ActionResult(True, f"Found {len(matches)} files, newest first.{opened}",
                        [_describe_file(p) for p in matches])


def known_folders() -> dict[str, Path]:
    home = Path.home()
    return {
        "home": home, "desktop": home / "Desktop", "documents": home / "Documents",
        "downloads": home / "Downloads", "pictures": home / "Pictures",
        "music": home / "Music", "movies": home / "Movies", "videos": home / "Movies",
        "notes": notes_dir(), "screenshots": data_dir() / "screenshots",
    }


def _resolve_folder(ctx, args: dict) -> dict:
    home = Path.home().resolve()
    wanted = args["folder"].strip()
    folders = known_folders()
    path = folders.get(wanted.lower().removesuffix(" folder"))
    if path is None:
        candidate = Path(wanted).expanduser()
        if not candidate.is_absolute():
            candidate = home / wanted
        path = candidate.resolve()
        # Only folders inside the home folder may be opened.
        if not path.is_relative_to(home):
            raise ActionError("I can only open folders inside your home folder.")
    if not path.is_dir():
        raise ActionError(f"I could not find a folder called {wanted}.")
    return {"folder": str(path)}


@action("open_folder", GROUP,
        "Open a folder in the file manager. Known names: desktop, documents, downloads, "
        "pictures, music, movies, home, notes, screenshots.",
        params={"folder": {"type": "string", "maxLength": 200}},
        required=["folder"],
        describe=lambda a: f"open the folder {Path(a['folder']).name}",
        prepare=_resolve_folder)
def open_folder(ctx, folder: str) -> ActionResult:
    laptop.open_path(Path(folder))
    return ActionResult(True, f"Opened the {Path(folder).name} folder.",
                        hi=f"{Path(folder).name} फ़ोल्डर खोल दिया है।")


@action("create_note", GROUP,
        "Save a short note as a text file in the notes folder.",
        params={"title": {"type": "string", "maxLength": 80},
                "text": {"type": "string", "maxLength": 4000, "multiline": True}},
        required=["title", "text"],
        describe=lambda a: f"save a note called {a['title']}",
        confirm_free=True)
def create_note(ctx, title: str, text: str) -> ActionResult:
    slug = re.sub(r"[^\w\- ]+", "", title).strip()[:50] or "note"
    path = notes_dir() / f"{time.strftime('%Y-%m-%d %H.%M')} {slug}.md"
    path.write_text(f"# {title}\n\n{text}\n", encoding="utf-8")
    return ActionResult(True, f"Saved the note {title}.", {"file": path.name},
                        hi=f"{title} नाम का नोट सेव कर दिया है।")


def _resolve_file_to_delete(ctx, args: dict) -> dict:
    """Find the one exact file to delete, so the question can name it."""
    home = Path.home().resolve()
    wanted = args["name"].strip()
    if wanted.startswith(("/", "~")):
        path = Path(wanted).expanduser().resolve()
    else:
        matches = laptop.find_files(wanted, limit=5)
        exact = [p for p in matches if p.name.lower() == wanted.lower()]
        matches = exact or matches
        if not matches:
            raise ActionError(f"I could not find a file called {wanted}.")
        if len(matches) > 1:
            names = ", ".join(p.name for p in matches[:4])
            raise ActionError(f"I found several files: {names}. Say the full name of one.")
        path = matches[0].resolve()
    if not path.is_file():
        raise ActionError(f"I could not find a file called {wanted}.")
    inside_home = path.is_relative_to(home)
    hidden = any(part.startswith(".") for part in path.relative_to(home).parts) if inside_home else True
    if not inside_home or hidden or "/Library/" in str(path):
        raise ActionError("I can only delete your own files in your home folder.")
    return {"name": str(path)}


@action("delete_file", GROUP,
        "Move one file to the Trash. The user is always asked to confirm first.",
        params={"name": {"type": "string", "maxLength": 300,
                         "description": "The file name, as exact as possible"}},
        required=["name"],
        describe=lambda a: (f"move the file {Path(a['name']).name} "
                            f"from {Path(a['name']).parent.name} to the Trash"),
        prepare=_resolve_file_to_delete, confirm=True, sensitive=True)
def delete_file(ctx, name: str) -> ActionResult:
    path = Path(name)
    laptop.move_to_trash(path)
    return ActionResult(True, f"Moved {path.name} to the Trash.",
                        hi=f"{path.name} को Trash में डाल दिया है।")
