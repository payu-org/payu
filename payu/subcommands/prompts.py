"""Shared helpers for interactive prompts used by payu subcommands.

:copyright: Copyright 2018 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""

import sys

import questionary

accessible_style = questionary.Style([
    # Question
    ("question", "bold"),

    # Input text
    ("text", "fg: default bold"),

    # Answer
    ("answer", "fg: default"),

    # Pointer
    ("pointer", "fg: default bold"),

    # Highlighted (selected in list)
    ("highlighted", "italic bold"),

    # --- Autocomplete dropdown ---
    ("completion-menu.completion", "bg: default fg: default italic"),
    ("completion-menu.completion.current", "bg: default fg: default bold"),

    # --- Validation error ---
    ("validation-toolbar", "reverse bold"),
])

custom_qmark = ">>"


def qprint(message):
    """Helper function to print messages in a consistent style."""
    questionary.print(message, style="bold")


def safe_ask(question_obj, help_handler=None):
    """A helper function to safely ask a question and handle KeyboardInterrupt.

    If help_handler is given, answering "?" calls it and asks again."""
    try:
        while True:
            answer = question_obj.ask()
            if answer is None:
                sys.exit(0)
            if help_handler is not None and answer == "?":
                help_handler()
                continue
            return answer
    except KeyboardInterrupt:
        sys.exit(0)
