"""Saved launch commands. Loading a profile never starts a process."""
import json
import os
import tempfile
from pathlib import Path


def validate(name, command):
    if not isinstance(name, str) or not isinstance(command, str):
        raise ValueError("Name and command must be text.")
    name, command = name.strip(), command.strip()
    if not (1 <= len(name) <= 80 and 1 <= len(command) <= 8192):
        raise ValueError("Enter a name (up to 80 characters) and a launch command.")
    if any(ord(ch) < 32 for ch in name + command):
        raise ValueError("Use a single line without control characters.")
    if command[0] == '"' and (command.find('"', 1) <= 1):
        raise ValueError("Quote paths with spaces and include the closing quote.")
    return name, command


class ProfileStore:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Saved apps file must contain names and commands.")
        profiles = {}
        for name, command in data.items():
            name, command = validate(name, command)
            if name.casefold() in {key.casefold() for key in profiles}:
                raise ValueError("Saved app names must be unique.")
            profiles[name] = command
        return profiles

    def save(self, profiles):
        for name, command in profiles.items():
            if validate(name, command) != (name, command):
                raise ValueError("Names and commands must be normalized.")
        if len(profiles) != len({name.casefold() for name in profiles}):
            raise ValueError("Saved app names must be unique.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        filename = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=self.path.parent, delete=False) as file:
                filename = file.name
                json.dump(profiles, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(filename, self.path)
        finally:
            if filename is not None:
                Path(filename).unlink(missing_ok=True)
