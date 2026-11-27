import calendar
import os
import pickle
import re
import shlex
import textwrap
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Self

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.formatted_text import ANSI
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style

    HAS_PT = True
except ImportError:  # працюємо і без prompt_toolkit
    HAS_PT = False
#1
# Кольори та рамки

os.system("")  # вмикає ANSI-кольори у консолі Windows

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[96m"
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
WHITE = "\033[97m"

ANSI_RE = re.compile(r"\033\[[0-9;]*m")
BOX_WIDTH = 52


def visible_len(text):
    return len(ANSI_RE.sub("", text))


def center(text, width):
    pad = max(width - visible_len(text), 0)
    left = pad // 2
    return " " * left + text + " " * (pad - left)


def wrap_colored(line, width):
    """Переносить задовгий рядок по словах, зберігаючи його колір."""
    if visible_len(line) <= width:
        return [line]
    plain = ANSI_RE.sub("", line)
    prefix = line.split(plain[:1], 1)[0]
    codes = "".join(ANSI_RE.findall(prefix))
    return [codes + part + RESET for part in textwrap.wrap(plain, width)]


def box(title_lines, body_lines=None, footer=None, width=BOX_WIDTH):
    """Малює рамку: заголовок, (тіло), (нижній рядок)."""
    inner = width - 2
    out = [CYAN + "┌" + "─" * inner + "┐" + RESET]
    for line in title_lines:
        out.append(CYAN + "│" + RESET + center(line, inner) + CYAN + "│" + RESET)
    if body_lines:
        out.append(CYAN + "├" + "─" * inner + "┤" + RESET)
        for raw in body_lines:
            for line in wrap_colored(raw, inner - 3):
                text = "  " + line
                pad = max(inner - visible_len(text), 0)
                out.append(CYAN + "│" + RESET + text + " " * pad + CYAN + "│" + RESET)
    if footer:
        out.append(CYAN + "├" + "─" * inner + "┤" + RESET)
        out.append(CYAN + "│" + RESET + center(footer, inner) + CYAN + "│" + RESET)
    out.append(CYAN + "└" + "─" * inner + "┘" + RESET)
    return "\n".join(out)


def key(text):
    return f"{BOLD}{CYAN}{text}{RESET}"


def ok(text):
    return f"{GREEN}✓ {text}{RESET}"


def err(text):
    return f"{RED}✗ {text}{RESET}"


def warn(text):
    return f"{YELLOW}{text}{RESET}"


def hint(text):
    return f"{CYAN}{text}{RESET}"
#
class Step:

    def __init__(self, key, label, hint_text, check=None, optional=False):
        self.key = key
        self.label = label
        self.hint = hint_text
        self.check = check or (lambda value, context, answers: None)
        self.optional = optional


class Cancelled(Exception):
    """Користувач натиснув Esc / ввів «скасувати»."""


CANCEL_WORDS = {"скасувати", "відміна", "cancel", "esc"}
YES_WORDS = {"", "так", "т", "y", "yes", "да"}
NO_WORDS = {"ні", "н", "n", "no", "нет"}


# ─────────────────────────── Введення ───────────────────────────


class _Input:
    """Читання рядків: з prompt_toolkit (підказки, Tab, Esc) або через input()."""

    def __init__(self, commands):
        self.cancel_key = "Esc" if HAS_PT else "«скасувати»"
        if not HAS_PT:
            return

        class CommandCompleter(Completer):
            def get_completions(self, document, complete_event):
                text = document.text_before_cursor
                if document.text_after_cursor or any(c.isspace() for c in text):
                    return
                for name, spec in commands.items():
                    if name.startswith(text.lower()):
                        yield Completion(
                            name, start_position=-len(text), display_meta=spec["desc"]
                        )

        style = Style.from_dict(
            {
                "completion-menu.completion": "bg:#0b1a2e #e6edf3",
                "completion-menu.completion.current": "bg:#1f6feb #ffffff bold",
                "completion-menu.meta.completion": "bg:#0b1a2e #9fb3c8",
                "completion-menu.meta.completion.current": "bg:#1f6feb #ffffff",
            }
        )

        def bindings():
            kb = KeyBindings()

            @kb.add("tab")
            def _complete(event):
                buffer = event.current_buffer
                if buffer.complete_state is None:
                    buffer.start_completion(select_first=True)
                else:
                    buffer.complete_next()

            @kb.add("escape", eager=True)
            def _cancel(event):
                event.app.exit(exception=Cancelled())

            @kb.add("c-d")
            def _finish(event):
                event.app.exit(exception=EOFError())

            return kb

        self.command_session = PromptSession(
            completer=CommandCompleter(),
            complete_while_typing=True,
            style=style,
            key_bindings=bindings(),
            bottom_toolbar=ANSI(
                f" {key('↑↓')} вибір   {key('Tab')} доповнити   {key('Enter')} виконати"
            ),
        )
        self.step_session = PromptSession(key_bindings=bindings())

    def command(self):
        prompt = f"{BOLD}{CYAN}> {RESET}"
        if HAS_PT:
            return self.command_session.prompt(ANSI(prompt))
        return input(prompt)

    def answer(self, prompt=f"  {CYAN}> {RESET}"):
        if HAS_PT:
            value = self.step_session.prompt(ANSI(prompt))
        else:
            value = input(prompt)
        if value.strip().lower() in CANCEL_WORDS:
            raise Cancelled()
        return value.strip()

#

def wizard(spec, context, answers, reader):
    """Запитує відсутні поля по одному, з перевіркою після кожного."""
    steps = spec["steps"]
    title = spec.get("title", spec["desc"])
    total = len(steps) + (1 if spec.get("confirm") else 0)
    footer = f"{key('Enter')} далі    {key(reader.cancel_key)} скасувати"

    for number, step in enumerate(steps, start=1):
        if step.key in answers:
            continue
        error = None
        while True:
            done = [
                ok(f"{s.label}: {answers[s.key]}")
                for s in steps
                if answers.get(s.key)
            ]
            body = done + [f"{BOLD}{WHITE}{step.label}:{RESET}", hint(step.hint)]
            if error:
                body.append(err(error))
            print()
            print(box([f"{BOLD}{title} · Крок {number} з {total}{RESET}"], body, footer))

            value = reader.answer()
            if not value and step.optional:
                answers[step.key] = ""
                break
            try:
                if not value:
                    raise ValueError("Поле не може бути порожнім.")
                step.check(value, context, answers)
            except ValueError as e:
                error = str(e)
                continue
            answers[step.key] = value
            break

    if spec.get("confirm"):
        summary = [
            f"{s.label}: {BOLD}{answers[s.key]}{RESET}" for s in steps if answers.get(s.key)
        ]
        note = spec.get("note", lambda a, c: None)(answers, context)
        if note:
            summary += ["", warn(note)]
        error = None
        while True:
            body = ["Перевірте дані:"] + summary + ["", hint("Зберегти? Введіть так / ні")]
            if error:
                body.append(err(error))
            print()
            print(
                box(
                    [f"{BOLD}{title} · Крок {total} з {total}{RESET}"],
                    body,
                    f"{key('Enter')} = так    {key(reader.cancel_key)} скасувати",
                )
            )
            answer = reader.answer().lower()
            if answer in YES_WORDS:
                return
            if answer in NO_WORDS:
                raise Cancelled()
            error = "Введіть «так» або «ні»."


def execute(name, args, spec, context, reader):
    """Швидке введення (усі параметри в рядку) або покроковий помічник.
    Повертає (текст_для_показу, чи_успішно)."""
    steps = spec.get("steps", [])

    if not steps and args:
        return err(f"Команда «{name}» не потребує параметрів. Введіть просто: {name}"), False
    if len(args) > len(steps):
        return err(
            "Забагато слів у команді. Значення з пробілами беріть у лапки: "
            f'{name} "Анна Марія" ...'
        ), False

    answers = {}
    quick = steps and len(args) >= len([s for s in steps if not s.optional])

    for step, value in zip(steps, args):
        try:
            step.check(value, context, answers)
        except ValueError as e:
            if quick:
                return err(f"{step.label}: {e}"), False
            break
        answers[step.key] = value

    if quick:
        for step in steps:
            answers.setdefault(step.key, "")
    elif steps:
        try:
            wizard(spec, context, answers, reader)
        except Cancelled:
            return warn("Скасовано. Нічого не змінено."), False

    try:
        result = spec["run"](answers, context)
    except ValueError as e:
        return err(str(e)), False
    return (ok(result) if spec.get("changes") else result), True


# menu
def parse_input(user_input):
    """Розбиває рядок з урахуванням лапок: add "Анна Марія" 0501234567.
    Кидає ValueError, якщо лапку не закрито."""
    parts = shlex.split(user_input)
    if not parts:
        return "", []
    command, *args = parts
    return command.lower(), args


def run_console(
        commands,
        context=None,
        title="Особистий помічник",
        subtitle="",
        tips=(),
        examples=(),
        after_command=None,
        on_exit=None,
):
    builtin = {
        "help": {"desc": "Список команд"},
        "hello": {"desc": "Привітання"},
        "exit": {"desc": "Вийти"},
        "close": {"desc": "Вийти"},
    }
    all_commands = {**commands, **builtin}
    reader = _Input(all_commands)

    header = [f"{BOLD}{WHITE}{title}{RESET}"] + ([subtitle] if subtitle else [])
    print(box(header))
    if tips:
        print(DIM + "-" * BOX_WIDTH + RESET)
        for line in tips:
            print(line)
    print(f"Список команд: {key('help')}")

    def show_help():
        rows = [f"  {key(n.ljust(14))} {s['desc']}" for n, s in all_commands.items()]
        lines = ["Доступні команди:"] + rows
        if examples:
            lines += ["", "Приклади:"] + [f"  {key(e)}" for e in examples]
        lines += [
            "",
            "Значення з пробілами — у лапках. Команду без параметрів",
            "можна ввести окремо — помічник запитає все по черзі.",
        ]
        print("\n".join(lines))

    try:
        while True:
            print()
            try:
                try:
                    name, args = parse_input(reader.command())
                except ValueError:
                    print(err("Перевірте лапки: кожна відкрита лапка має бути закрита."))
                    continue

                if not name:
                    continue
                if name in ("exit", "close"):
                    if args:
                        print(err(f"Команда «{name}» не потребує параметрів."))
                        continue
                    break
                if name == "help":
                    show_help()
                    continue
                if name == "hello":
                    print(f"Чим можу допомогти? Список команд: {key('help')}")
                    continue
                if name not in commands:
                    similar = [c for c in all_commands if c.startswith(name[:2])]
                    tip = f" Можливо, ви мали на увазі: {', '.join(similar)}?" if similar else ""
                    print(err(f"Невідома команда «{name}».{tip}")
                          + f"\nВведіть {key('help')} або натисніть {key('Tab')}.")
                    continue

                spec = commands[name]
                text, success = execute(name, args, spec, context, reader)
                print(text)
                if success and spec.get("changes") and after_command:
                    after_command(context)
            except Cancelled:
                print(warn("Дію скасовано. Введіть наступну команду."))
            except KeyboardInterrupt:
                # Ctrl+C не вбиває програму — щоб випадково не втратити роботу.
                print("\n" + warn("Для виходу введіть exit. Esc — скасувати поточну дію."))
    except EOFError:  # Ctrl+D
        pass

    if on_exit:
        on_exit(context)
    print(ok("До побачення!"))

# Contacts
@dataclass
class Contact:
    name: str
    phone_numbers: list[str]
    emails: list[str]
    address: str | None = None
    birthday: date | None = None

    def __post_init__(self):
        self.__validate_name(self.name)
        self.__validate_phone_number(self.phone_numbers)
        self.__validate_email(self.emails)
        self.__validate_address(self.address)
        _ = self.__validate_birthday(self.birthday)

    def __validate_name(self, name: str) -> None:
        if not isinstance(name, str):
            raise TypeError('Name must be a string')
        if name.strip() == '':
            raise ValueError('Name cannot be empty or white space')

    def __validate_phone_number(self, phone_number: list[str]) -> None:
        if not isinstance(phone_number, list):
            raise TypeError('Phone number must be a list')
        for number in phone_number:
            if not isinstance(number, str):
                raise TypeError('Phone number must be a string')
            if re.match(r'^\d{10}$', number) is None:
                raise ValueError(f'Phone number must be a 10-digit number. Bad value: {number}')

    def __validate_email(self, email: list[str]) -> None:
        email_re = re.compile(
            r"^(?=.{1,254}$)"  # overall length limit
            r"(?=.{1,64}@)"  # local part length limit
            r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"  # local part start
            r"(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"  # dot-separated local parts
            r"@"
            r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"  # domain labels
            r"[A-Za-z]{2,63}$"  # top-level domain
        )

        if not isinstance(email, list):
            raise TypeError('Email must be a list')
        for email_address in email:
            if not isinstance(email_address, str):
                raise TypeError('Email must be a string')
            if email_re.fullmatch(email_address) is None:
                raise ValueError(f'Email must be a valid email address. Bad value: {email_address}')

    def __validate_address(self, address: str | None) -> None:
        if address is not None and not isinstance(address, str):
            raise TypeError('Address must be a string or None')

    def __validate_birthday(self, birthday: str | date | None) -> date | None:
        if birthday is None or isinstance(birthday, date):
            return birthday
        if isinstance(birthday, str):
            try:
                birthday_as_date = datetime.strptime(birthday, '%d.%m.%Y')
                return birthday_as_date
            except ValueError:
                raise ValueError("Invalid date format. Use DD.MM.YYYY")

    def add_email(self, email: str) -> None:
        if email in self.emails:
            raise ValueError(f'Email {email} already exists in contact {self.name}')
        self.__validate_email([email])
        self.emails.append(email)

    def remove_email(self, email: str) -> None:
        if email not in self.emails:
            raise ValueError(f'Email {email} not found in contact {self.name}')
        self.emails.remove(email)

    def add_address(self, address: str) -> None:
        self.__validate_address(address)
        self.address = address

    def remove_address(self) -> None:
        self.address = None

    def add_birthday(self, birthday: str) -> None:
        validated_birthday = self.__validate_birthday(birthday)
        self.birthday = validated_birthday

    def remove_birthday(self) -> None:
        self.birthday = None

    def add_phone_number(self, number: str) -> None:
        if number in self.phone_numbers:
            raise ValueError(f'Phone number {number} already exists in contact {self.name}')
        self.__validate_phone_number([number])
        self.phone_numbers.append(number)

    def remove_phone_number(self, number: str) -> None:
        if number not in self.phone_numbers:
            raise ValueError(f'Phone number {number} not found in contact {self.name}')
        self.phone_numbers.remove(number)

    def purge_phone_numbers(self) -> None:
        self.phone_numbers = []

# 3 Noterecord

@dataclass
class NoteRecord:
    title: str
    text: str
    tags: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.__validate_title(self.title)
        self.__validate_text(self.text)
        self.__validate_tags(self.tags)

    def __validate_title(self, title: str) -> None:
        if not isinstance(title, str):
            raise TypeError('Title must be a string')
        if title.strip() == '':
            raise ValueError('Title cannot be empty or white space')

    def __validate_text(self, text: str) -> None:
        if not isinstance(text, str):
            raise TypeError('Text must be a string')
        if text.strip() == '':
            raise ValueError('Text cannot be empty or white space')

    def __validate_tags(self, tags: list[str]) -> None:
        if not isinstance(tags, list):
            raise TypeError('Tags must be a list')
        for tag in tags:
            if not isinstance(tag, str):
                raise TypeError('Tags must be a string')
            if tag.strip() == '':
                raise ValueError('Tags cannot be empty or white space')

    def add_title(self, title: str) -> None:
        self.__validate_title(title)
        self.title = title

    def add_text(self, text: str) -> None:
        self.__validate_text(text)
        self.text = text

    def add_tag(self, tag: str) -> None:
        self.__validate_tags([tag])
        self.tags.append(tag)

    def remove_tag(self, tag: str) -> None:
        if tag not in self.tags:
            raise ValueError(f'tag {tag} not found in tags {self.tags}')
        self.tags.remove(tag)

# 4 Adressbook
class AddressBook:

    def __init__(self, contacts: list[Contact]):
        self.contacts = contacts

    def find_contact(self, predicate: str) -> list[Contact]:
        result: list[Contact] = []
        for contact in self.contacts:
            if contact.name == predicate or predicate in contact.emails or predicate in contact.phone_numbers:
                result.append(contact)
        return result

    def add_contact(
            self, name: str,
            phone: str,
            email: str | None,
            address: str | None,
            birthday: date | None
    ) -> None:
        if self.find_contact(name):
            raise ValueError(f'Contact {name} already exists')
        self.contacts.append(
            Contact(
                name=name,
                phone_numbers=[phone],
                emails=[email] if email is not None else [],
                address=address,
                birthday=birthday
            )
        )

    def remove_contact_by_name(self, name: str) -> None:
        counter: int = 0
        while counter < len(self.contacts):
            if self.contacts[counter].name == name:
                del self.contacts[counter]
                break
            else:
                counter += 1

    def get_upcoming_birthdays(self, n_days: int) -> list[dict[str, str | date]]:
        result: list[dict[str, str | date]] = []
        now: date = date.today()
        n_days_later: date = date.today() + timedelta(days=n_days)

        for contact in self.contacts:
            if contact.birthday is None:
                continue

            coming_birthday: date = date(
                year=n_days_later.year,
                month=contact.birthday.month,
                day=contact.birthday.day
            ) if not (contact.birthday.month == 2 and contact.birthday.day == 29 and not calendar.isleap(
                n_days_later.year)) else date(
                # leap year case
                year=n_days_later.year,
                month=contact.birthday.month,
                day=contact.birthday.day - 1 if not calendar.isleap(n_days_later.year) else contact.birthday.day
            )

            if now <= coming_birthday < n_days_later:
                result.append(
                    {
                        'name': contact.name,
                        'congratulation_date': coming_birthday,
                    }
                )

        return result

    @classmethod
    def from_bin(cls, bin_path: str) -> Self:
        with open(bin_path, "rb") as file:
            return pickle.load(file)

    def to_bin(self, bin_path: str) -> None:
        with open(bin_path, "wb") as file:
            pickle.dump(self, file)

# 5 Notes

class Notes:

    def __init__(self, notes: list[NoteRecord]):
        self.notes = notes

    def add_note(
            self, title: str,
            text: str,
            tags: str | None,
    ) -> None:
        self.notes.append(
            NoteRecord(
                title=title,
                text=text,
                tags=[tags] if tags is not None else [],
            )
        )

    def show_notes(self) -> list[NoteRecord]:
        return self.notes

    def find_note(self, literal: str) -> NoteRecord | None:
        for note in self.notes:
            if note.title == literal:
                return note
        return None

    def remove_note(self, title: str) -> None:
        note = self.find_note(title)
        if note is None:
            raise ValueError("(Note is not finded")
        self.notes.remove(note)

    def edit_note(self, title: str, text: str) -> None:
        note = self.find_note(title)
        if note is None:
            raise ValueError("Note is not found")
        note.add_text(text)

    def find_by_tags(self, tag: str) -> list[NoteRecord]:
        result = []
        for note in self.notes:
            if tag in note.tags:
                result.append(note)
        return result

    def sort_by_tags(self):
        return sorted(self.notes, key=lambda note: note.tags)

    @classmethod
    def from_bin(cls, bin_path: str) -> Self:
        with open(bin_path, "rb") as file:
            return pickle.load(file)

    def to_bin(self, bin_path: str) -> None:
        with open(bin_path, "wb") as file:
            pickle.dump(self, file)

# 6
DATA_DIR = Path(__file__).resolve().parent / "data"
FILES = {"book": (DATA_DIR / "contacts.bin", AddressBook, "контактів"),
         "notes": (DATA_DIR / "notes.bin", Notes, "нотаток")}


class Context:
    """Те, що консоль передає в кожну команду: book і notes."""

def load_data():
    ctx, messages = Context(), []
    for attr, (path, cls, what) in FILES.items():
        setattr(ctx, attr, cls([]))
        if path.exists():
            try:
                setattr(ctx, attr, cls.from_bin(str(path)))
            except Exception:
                messages.append(err(f"Не вдалося прочитати файл {what}. Починаємо з порожнього."))
    return ctx, messages


def save_data(ctx):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        for attr, (path, _, _) in FILES.items():
            getattr(ctx, attr).to_bin(str(path))
    except OSError:
        print(err("Не вдалося зберегти дані у файл."))

#6
def parse_birthday(value):
    try:
        return datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        raise ValueError("Дата має бути у форматі ДД.ММ.РРРР, наприклад 15.03.1950.")


def get_contact(ctx, name):
    for c in ctx.book.find_contact(name):
        if c.name == name:
            return c
    raise ValueError(f"Контакт «{name}» не знайдено.")


def get_note(ctx, title):
    note = ctx.notes.find_note(title)
    if note is None:
        raise ValueError(f"Нотатку «{title}» не знайдено.")
    return note


def format_contact(c):
    rows = [("Телефон", ", ".join(c.phone_numbers)), ("Email", ", ".join(c.emails)), ("Адреса", c.address),
            ("День народження", c.birthday.strftime("%d.%m.%Y") if c.birthday else "")]
    return "\n".join([c.name] + [f"  {k}: {v}" for k, v in rows if v])


def format_note(n):
    tags = f"  [{', '.join(n.tags)}]" if n.tags else ""
    return f"{n.title}{tags}\n  {n.text}"


def listing(items, fmt, empty):
    return "\n".join(map(fmt, items)) if items else warn(empty)

#
def check(rule, message=""):
    """rule(value, ctx) -> True, якщо все добре (або сам кидає ValueError)."""

    def checker(value, ctx, answers):
        if value and not rule(value, ctx):
            raise ValueError(message.format(value=value))

    return checker


def valid_email(value, ctx):
    try:
        Contact(name="check", phone_numbers=[], emails=[value])  # перевірка з класу Contact
        return True
    except ValueError:
        return False


new_name = check(lambda v, c: not any(x.name == v for x in c.book.find_contact(v)), "Контакт «{value}» вже існує.")
old_name = check(lambda v, c: get_contact(c, v))
phone = check(lambda v, c: re.match(r"^\d{10}$", v), "Телефон — це 10 цифр, наприклад 0501234567.")
email = check(valid_email, "Невірний email, приклад: anna@gmail.com.")
birthday = check(lambda v, c: parse_birthday(v))
days = check(lambda v, c: v.isdigit() and int(v) > 0, "Введіть кількість днів цілим числом, наприклад 7.")
new_title = check(lambda v, c: c.notes.find_note(v) is None, "Нотатка «{value}» вже існує.")
old_title = check(lambda v, c: get_note(c, v))
tag = check(lambda v, c: " " not in v, "Тег — одне слово без пробілів, наприклад: лікар.")

NAME = Step("name", "Ім'я", "Ім'я контакту, наприклад: Анна", old_name)
TITLE = Step("title", "Назва нотатки", "Назва нотатки, наприклад: Ліки", old_title)
PHONE_HINT, EMAIL_HINT, ADDR_HINT = "10 цифр, наприклад 0501234567", "Наприклад anna@gmail.com", "Наприклад: Київ, вул. Садова 5"


# Commands

def action(desc, do, message, steps, confirm=False):
    """Команда, що змінює дані: do(answers, ctx), потім показати message."""

    def run(a, ctx):
        do(a, ctx)
        return message.format(**a)

    return {"desc": desc, "steps": steps, "confirm": confirm, "changes": True, "run": run}


def contact_cmd(desc, method, field, message, step=None):
    """Команда «ім'я (+ значення) → метод Contact»."""
    do = lambda a, c: getattr(get_contact(c, a["name"]), method)(*([a[field]] if field else []))
    return action(desc, do, message, [NAME] + ([step] if step else []))


def add_contact(a, ctx):
    ctx.book.add_contact(name=a["name"], phone=a["phone"], email=a["email"] or None, address=a["address"] or None,
                         birthday=parse_birthday(a["birthday"]) if a["birthday"] else None)


def delete_contact(a, ctx):
    get_contact(ctx, a["name"])
    ctx.book.remove_contact_by_name(a["name"])


def add_tag(a, ctx):
    note = get_note(ctx, a["title"])
    if a["tag"] in note.tags:
        raise ValueError(f"Тег «{a['tag']}» вже є у цій нотатці.")
    note.add_tag(a["tag"])


def birthdays_text(a, ctx):
    items = ctx.book.get_upcoming_birthdays(int(a["days"]))
    return listing(items, lambda i: f"{i['name']}: {i['congratulation_date'].strftime('%d.%m.%Y')}",
                   "Найближчим часом днів народження немає.")


COMMANDS = {
    # Контакти
    "add": {**action("Додати контакт", add_contact, "Контакт «{name}» додано.", [
        Step("name", "Ім'я", "Ім'я контакту, наприклад: Анна", new_name),
        Step("phone", "Телефон", PHONE_HINT, phone),
        Step("email", "Email", EMAIL_HINT + " (Enter — пропустити)", email, optional=True),
        Step("address", "Адреса", ADDR_HINT + " (Enter — пропустити)", optional=True),
        Step("birthday", "День народження", "ДД.ММ.РРРР (Enter — пропустити)", birthday, optional=True),
    ], confirm=True), "title": "Новий контакт"},
    "add-phone": contact_cmd("Додати телефон до контакту", "add_phone_number", "phone",
                             "Телефон {phone} додано до «{name}».", Step("phone", "Телефон", PHONE_HINT, phone)),
    "remove-phone": contact_cmd("Видалити телефон контакту", "remove_phone_number", "phone",
                                "Телефон {phone} видалено у «{name}».",
                                Step("phone", "Телефон", "Який номер видалити")),
    "add-email": contact_cmd("Додати email до контакту", "add_email", "email",
                             "Email {email} додано до «{name}».", Step("email", "Email", EMAIL_HINT, email)),
    "remove-email": contact_cmd("Видалити email контакту", "remove_email", "email",
                                "Email {email} видалено у «{name}».", Step("email", "Email", "Який email видалити")),
    "set-address": contact_cmd("Вказати адресу контакту", "add_address", "address",
                               "Адресу для «{name}» збережено.", Step("address", "Адреса", ADDR_HINT)),
    "remove-address": contact_cmd("Видалити адресу контакту", "remove_address", None, "Адресу у «{name}» видалено."),
    "set-birthday": contact_cmd("Вказати день народження", "add_birthday", "birthday",
                                "День народження для «{name}» збережено.",
                                Step("birthday", "День народження", "ДД.ММ.РРРР, наприклад 15.03.1950", birthday)),
    "remove-birthday": contact_cmd("Видалити день народження", "remove_birthday", None,
                                   "День народження у «{name}» видалено."),
    "delete": action("Видалити контакт", delete_contact, "Контакт «{name}» видалено.", [NAME], confirm=True),
    "find": {"desc": "Знайти контакт (ім'я, телефон або email)",
             "steps": [Step("query", "Що шукаємо", "Точне ім'я, телефон або email")],
             "run": lambda a, c: listing(c.book.find_contact(a["query"]), format_contact, "Нічого не знайдено.")},
    "all": {"desc": "Усі контакти",
            "run": lambda a, c: listing(c.book.contacts, format_contact, "Контактів поки немає.")},
    "birthdays": {"desc": "Дні народження найближчими днями",
                  "steps": [Step("days", "Скільки днів", "Наприклад 7", days)], "run": birthdays_text},
    # Нотатки
    "add-note": {**action("Додати нотатку", lambda a, c: c.notes.add_note(a["title"], a["text"], a["tag"] or None),
                          "Нотатку «{title}» додано.", [
                              Step("title", "Назва нотатки", "Наприклад: Ліки", new_title),
                              Step("text", "Текст", "Що записати"),
                              Step("tag", "Тег", "Одне слово, наприклад: лікар (Enter — пропустити)", tag,
                                   optional=True),
                          ], confirm=True), "title": "Нова нотатка"},
    "edit-note": action("Змінити текст нотатки", lambda a, c: c.notes.edit_note(a["title"], a["text"]),
                        "Нотатку «{title}» змінено.",
                        [TITLE, Step("text", "Новий текст", "Що записати замість старого")], confirm=True),
    "delete-note": action("Видалити нотатку", lambda a, c: c.notes.remove_note(a["title"]),
                          "Нотатку «{title}» видалено.", [TITLE], confirm=True),
    "add-tag": action("Додати тег до нотатки", add_tag, "Тег «{tag}» додано до «{title}».",
                      [TITLE, Step("tag", "Тег", "Одне слово, наприклад: лікар", tag)]),
    "remove-tag": action("Видалити тег з нотатки", lambda a, c: get_note(c, a["title"]).remove_tag(a["tag"]),
                         "Тег «{tag}» видалено з «{title}».", [TITLE, Step("tag", "Тег", "Який тег видалити")]),
    "find-note": {"desc": "Знайти нотатку за назвою", "steps": [Step("title", "Назва нотатки", "Точна назва")],
                  "run": lambda a, c: format_note(get_note(c, a["title"]))},
    "find-tag": {"desc": "Знайти нотатки за тегом", "steps": [Step("tag", "Тег", "Наприклад: лікар")],
                 "run": lambda a, c: listing(c.notes.find_by_tags(a["tag"]), format_note,
                                             "Нотаток з таким тегом немає.")},
    "notes": {"desc": "Усі нотатки",
              "run": lambda a, c: listing(c.notes.show_notes(), format_note, "Нотаток поки немає.")},
    "notes-by-tag": {"desc": "Нотатки, відсортовані за тегами",
                     "run": lambda a, c: listing(c.notes.sort_by_tags(), format_note, "Нотаток поки немає.")},
}


def main():
    ctx, messages = load_data()
    for message in messages:
        print(message)
    run_console(COMMANDS, context=ctx, title="Особистий помічник", subtitle="Контакти та нотатки",
                examples=('add "Анна Марія" 0501234567', "birthdays 7",
                          'add-note Ліки "Пити вітамін D зранку" лікар', "find-tag лікар"),
                after_command=save_data, on_exit=save_data)


if __name__ == '__main__':
    main()