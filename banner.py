#imports
import os
import sys

#the banner the user supplied, minus the escape-code soup
banner = [
    "                                         ",
    "                         ░░░             ",
    " ▒▒░░▀▀████  ▒▒░░  ████  ████  ▒▒░░▀▀    ",
    " ▒▒▒▒  ░░██  ▒▒▒▒  ░░██  ░░██  ▒▒▒▒  ░░  ",
    " ▒▒▒▒▄▄▓▒░░  ▒▒▒▒  ░░░░  ░░░░  ▒▒▒▒  ░░░░",
    " ▓▓▒▒        ▓▓▒▒  ▒▒░░  ▒▒░░  ▓▓▒▒  ▒▒░░",
    " ▓▓▓▓  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒",
    " ▓▓▓▓  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒  ▒▒▒▒  ▓▓▓▓  ▒▒▒▒",
    " ▓▓▓▓▄▄▓▓▒▒  ▓▓▓▓▄▄▓▓▒▒▄▄▓▓▒▒  ▓▓▓▓▄▄▓▓▒▒",
    "                               ▓▓▓▓      ",
    "                               ▓▓█▓      ",
    "                                         ",
    "                                         "
]


def print_banner():
    if sys.stdout is None:
        return #pythonw has no console
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
    if os.environ.get("COLORTERM") in ("truecolor", "24bit"):
        green = "\x1b[38;2;17;238;138m"
    elif "256color" in os.environ.get("TERM", ""):
        green = "\x1b[38;5;48m"
    else:
        green = "\x1b[92m"
    try:
        for line in banner:
            if color:
                print(green + line + "\x1b[0m")
            else:
                print(line)
    except (OSError, UnicodeError):
        pass #a terminal without block characters shouldn't stop the app
