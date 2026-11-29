# foxfactory-analytics-django

Send server-side events from Django to [Foxfactory Analytics](https://analytics.foxfactory.pl).

```python
from foxfactory_analytics import track

track("signup", {"plan": "pro"}, request=request)
```

- **Easy to call.** `track()` never raises because of the network. Events are sent in the
  background, in batches, with retries.
- **Safe with transactions.** By default an event is sent only after the surrounding database
  transaction commits, and it is dropped on rollback.
- **Simple to test.** `capture()` records events in your tests without any HTTP calls.
- **No extra dependencies.** It uses Django and the standard library only. Celery is optional.

It covers the **server API** (`POST /api/v1/events`). The website tracker (`<script src=".../t.js">`)
goes straight into your templates and is not part of this package.

---

- [Install](#install)
- [Configure](#configure)
- [Track events](#track-events)
- [Who did it: `visitor_id`](#who-did-it-visitor_id)
- [Delivery: thread, Celery or sync](#delivery-thread-celery-or-sync)
- [Testing your code](#testing-your-code)
- [Checking the setup on a server](#checking-the-setup-on-a-server)
- [All settings](#all-settings)
- [Webhooks](#webhooks)
- [How it behaves when things go wrong](#how-it-behaves-when-things-go-wrong)
- [Developing this package](#developing-this-package)

## Install

The package is not on PyPI. You install it from this (private) GitHub repository, pinned to a
tag. Add one of these lines to your project's `requirements.txt`:

```text
# Over SSH: works wherever the machine has a GitHub SSH key with access to the repo
foxfactory-analytics-django @ git+ssh://git@github.com/Foxfactory-pl/foxfactory-analytics-django.git@v0.1.1

# Over HTTPS with a token, e.g. in CI or Docker builds (pip expands ${VAR} in requirements files)
foxfactory-analytics-django @ git+https://${GITHUB_TOKEN}@github.com/Foxfactory-pl/foxfactory-analytics-django.git@v0.1.1
```

To use the Celery transport, install with the extra: `foxfactory-analytics-django[celery] @ git+ssh://...`.

Other tools:

```bash
pip install "foxfactory-analytics-django @ git+ssh://git@github.com/Foxfactory-pl/foxfactory-analytics-django.git@v0.1.1"
```

```bash
uv add "foxfactory-analytics-django @ git+ssh://git@github.com/Foxfactory-pl/foxfactory-analytics-django.git" --tag v0.1.1
```

```bash
poetry add "git+ssh://git@github.com/Foxfactory-pl/foxfactory-analytics-django.git#v0.1.1"
```

Some notes on access:

- **On your own machine:** your usual GitHub SSH key works if it can read the repo. If the key
  with access is set only for some directories (`includeIf "gitdir:..."` with
  `core.sshCommand`), it won't apply here. pip and uv clone into a temp or cache directory
  outside those folders. In that case run the install with the key given explicitly, in your
  local terminal:
  `GIT_SSH_COMMAND="ssh -i ~/path/to/key" pip install -r requirements.txt`. You can also add a
  `Host github.com` / `IdentityFile` entry to `~/.ssh/config`.
- **On a server:** the simplest way is a read-only **deploy key**. On the server, as the user
  that runs `pip install`, create one with `ssh-keygen -t ed25519 -f ~/.ssh/foxfactory_analytics`.
  Then add the `.pub` part on GitHub under *repo -> Settings -> Deploy keys*.
- **In GitHub Actions** (in another repository): use a fine-grained personal access token or a
  GitHub App token with read access to this repo, exposed as `GITHUB_TOKEN`, and use the
  HTTPS line.
- **Upgrading:** change the tag in `requirements.txt` (for example `@v0.2.0`) and reinstall.
  Pin a tag, not `main`. That way every deploy installs the same code.

Requires Python 3.10+ and Django 4.2+.

## Configure

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "foxfactory_analytics",
]

FOXFACTORY_ANALYTICS = {
    "API_KEY": env("FOXFACTORY_ANALYTICS_API_KEY", default=None),  # fa_sk_...
}
```

That's all you need. Notes:

- Get the key in the analytics dashboard: **App -> Integrations -> API keys -> Create**. It is
  shown only once. Keep it in your environment or secrets, not in git. The key also identifies
  the app, so there is no app id to set.
- **No key, no sending:** without `API_KEY`, `track()` checks the event and then does nothing.
  So dev machines and CI send nothing unless you configure them to.
- There are no models or migrations, and no URLs to include.
- `manage.py check` warns about typos in the settings, a missing key when `ENABLED` is
  `True`, an unknown transport, and so on.

## Track events

```python
from foxfactory_analytics import track

def signup_view(request):
    user = create_user(...)
    track("signup", {"plan": "pro", "source": "landing"}, user=user)
    ...

def checkout_complete(order, request):
    track(
        "order.paid",
        {"amount": order.total, "currency": "PLN", "items": order.lines.count()},
        request=request,
        idempotency_key=f"order-paid-{order.pk}",   # counted once even if this runs twice
    )

# Outside a request (Celery task, management command, cron): pass the user, or nothing at all
track("subscription.renewed", {"plan": sub.plan}, user=sub.owner)
track("nightly_import.finished", {"rows": 1200})
```

### Arguments of `track(name, props=None, *, ...)`

| argument | |
|---|---|
| `name` | Required. 1–100 characters from `A-Z a-z 0-9 _ . : -`, for example `signup`, `order.paid`, `invoice:sent`. |
| `props` | A flat dict, at most 30 keys. Values can be `str` (up to 500 characters), `int`, `float` or `bool`. `Decimal`, `datetime`/`date`, `UUID` and `Enum` are converted for you. Keys whose value is `None` are left out. Lists and dicts are not allowed. |
| `request` | The current `HttpRequest`. Gives the user (from `request.user`) and the `path`. |
| `user` | Who did it, if not `request.user`. See [visitor_id](#who-did-it-visitor_id). |
| `visitor_id` | Set the visitor explicitly (str or int, up to 200 characters). |
| `path` | A page path starting with `/`. Defaults to `request.path` when you pass `request`. |
| `occurred_at` | An aware `datetime`. Defaults to now. The server accepts up to 7 days in the past. |
| `idempotency_key` | Printable ASCII, up to 100 characters. The server ignores repeats within 48 hours. If you leave it out, a random key is generated. That key still protects retries of the same send, but not your code running twice. |
| `on_commit` | `True` / `False` overrides the `ON_COMMIT` setting for this one call. |

It returns the `Event` that was queued, or `None` if the event was invalid and dropped.

Where these events show up in the dashboard: **Events** (counts, properties, charts), event
**goals**, and the "recent events" feed, with source `api`. They have no browser visit. So they
don't count toward visits, bounce rate or visit-level filters, but events that have a
`visitor_id` do count as visitors.

### Decorator for views

```python
from django.utils.decorators import method_decorator
from foxfactory_analytics import tracked

@tracked("newsletter.subscribed")
def subscribe(request): ...

# props from the request/response; only 2xx/3xx responses are tracked by default
@tracked("search", props=lambda request, response: {"q_len": len(request.GET.get("q", ""))})
def search(request): ...

@method_decorator(tracked("contact.sent"), name="post")
class ContactView(FormView): ...
```

`only_success=False` tracks every response, error responses too.

### Scripts and management commands

The background thread sends events at most `FLUSH_INTERVAL` (1 s) after they're tracked, and
again when the process exits. A short script can call `flush()` at the end if it must be sure
everything went out:

```python
from foxfactory_analytics import flush, track

for row in rows:
    track("import.row", {"kind": row.kind})
flush(timeout=10)  # True when the queue is empty
```

## Who did it: `visitor_id`

Pass `request=` or `user=` and the visitor is filled in for you:

- An authenticated user sends `visitor_id = "user:<pk>"`, for example `"user:42"`.
- An anonymous user or no user sends no `visitor_id`. The event still counts as an event, just
  not as a visitor.

The server never stores this value. It keeps only an HMAC of it combined with the app, so the
same user maps to the same visitor on every day. That's what makes "unique users who paid" and
event goals work for server events.

To send something else (a UUID field, an account id, the session for anonymous visitors),
point `VISITOR_ID` at your own function:

```python
# myproject/analytics.py
def visitor_id(user, request):
    if user is not None and user.is_authenticated:
        return f"user:{user.public_id}"
    return None

# settings.py
FOXFACTORY_ANALYTICS = {
    "API_KEY": ...,
    "VISITOR_ID": "myproject.analytics.visitor_id",   # or the function itself; None disables it
}
```

The function gets `(user, request)`, and either one may be `None`. An explicit
`track(..., visitor_id=...)` always wins.

## Delivery: thread, Celery or sync

Choose with `FOXFACTORY_ANALYTICS["TRANSPORT"]`:

| | how | use when |
|---|---|---|
| `"thread"` (default) | An in-memory queue in each process, drained by a daemon thread. Sends batches of up to 100 events. Restarts after a fork (gunicorn/uWSGI preload). Flushes at exit for up to `SHUTDOWN_TIMEOUT` seconds. | Almost always. It adds no latency to requests and needs no extra infrastructure. |
| `"celery"` | Each event becomes one `foxfactory_analytics.send_events` task. The worker makes the HTTP call. | You already run Celery and want events to survive a web process being killed. Route the task with `CELERY_QUEUE`. |
| `"sync"` | The HTTP call happens inside `track()`, using `TIMEOUT` and the retries. | Scripts, one-off jobs, or debugging. In request handling it makes your response wait. |

The trade-off of `"thread"`: events still queued in memory are lost if a process is killed
hard (SIGKILL, OOM). A normal interpreter exit flushes them through `atexit`. For analytics
that's usually acceptable. If it isn't, use `"celery"`. Under a server that skips `atexit`
when stopping workers, call `flush()` from its worker-exit hook, for example gunicorn's
`worker_exit` in `gunicorn.conf.py`:

```python
def worker_exit(server, worker):
    from foxfactory_analytics import flush
    flush(timeout=5)
```

Celery setup: install the `[celery]` extra and keep `"foxfactory_analytics"` in
`INSTALLED_APPS`. The usual `app.autodiscover_tasks()` then finds the task, and no other
configuration is needed.

### Transactions (`ON_COMMIT`)

With `ON_COMMIT: True` (the default), an event tracked inside `transaction.atomic()` (or under
`ATOMIC_REQUESTS`) is handed to the transport only when the transaction commits. If the
transaction rolls back, the event is dropped. Outside a transaction it goes out right away.
To send even if the transaction fails, use `track(..., on_commit=False)`, for example for a
"payment_failed" event you want to keep.

## Testing your code

`capture()` records events instead of sending them:

```python
from foxfactory_analytics.testing import capture

def test_signup_is_tracked(client):
    with capture() as events:
        client.post("/signup/", {"email": "a@b.c", "plan": "pro"})

    assert events.names == ["signup"]
    assert events[0].props == {"plan": "pro"}
    assert events[0].visitor_id.startswith("user:")
    assert events.named("signup")[0].path == "/signup/"
```

Inside `capture()`:

- events are recorded even when analytics is disabled (no `API_KEY`);
- `ON_COMMIT` is ignored, so events also show up inside `TestCase`, whose transaction never
  commits;
- invalid events raise `InvalidEvent`, so a typo in an event name fails the test.

Outside `capture()`, the test settings don't send anything as long as they have no `API_KEY`.

## Checking the setup on a server

On the deployed server, in the project directory and as the user and environment that run the
app (so it picks up the real settings and key), run:

```bash
python manage.py analytics_test_event
```

```text
Sent 'test_event' to https://analytics.foxfactory.pl/api/v1/events: accepted=1 duplicates=0
```

It sends synchronously and fails with a clear message, such as `401 api_key.invalid` or a
network error. Then open **App -> Integrations** in the dashboard and watch the event arrive.
Options: `--name`, `--props '{"a": 1}'`, `--visitor-id`.

## All settings

```python
FOXFACTORY_ANALYTICS = {
    "API_KEY": None,                       # fa_sk_... (required to send)
    "API_URL": "https://analytics.foxfactory.pl",   # e.g. http://localhost:8100 for a local analytics
    "ENABLED": None,                       # None: on when API_KEY is set; False: never send
    "TRANSPORT": "thread",                 # "thread" | "celery" | "sync"
    "ON_COMMIT": True,                     # wait for the transaction to commit
    "TIMEOUT": 5.0,                        # seconds per HTTP request
    "MAX_RETRIES": 3,                      # retries on network errors, 5xx and 429
    "BATCH_SIZE": 100,                     # events per request (server max 100)
    "FLUSH_INTERVAL": 1.0,                 # thread: seconds to wait for a batch to fill
    "MAX_QUEUE_SIZE": 10_000,              # thread: events kept in memory before dropping new ones
    "SHUTDOWN_TIMEOUT": 5.0,               # thread: seconds to flush at process exit
    "CELERY_QUEUE": None,                  # celery: queue name, None = default queue
    "VISITOR_ID": "foxfactory_analytics.events.default_visitor_id",  # fn(user, request) or None
    "INCLUDE_PATH": True,                  # send request.path as the event path
    "DEFAULT_PROPS": {},                   # merged into every event, e.g. {"env": "prod"}
    "STRICT": None,                        # raise InvalidEvent instead of logging; None = DEBUG
}
```

Settings are read on every call, so `override_settings` / pytest-django's `settings` fixture
work in tests.

## Webhooks

Webhooks are the other way into analytics, and they don't involve your Django app. In the
dashboard (**App -> Integrations -> Webhooks**) you create a URL like
`https://analytics.foxfactory.pl/hook/<token>` and paste it into a third-party service
(Stripe, GitHub, a form builder). That service then posts to analytics directly. The event name
comes from the webhook's `event_name` or from a field of the payload (for example `type` for
Stripe), and the props from the payload's scalar fields.

So this package has nothing to do for webhooks. Use them for services that can call a URL.
Use `track()` for what happens in your own code, where you control the event name, the props,
the visitor and idempotency.

## How it behaves when things go wrong

| situation | what happens |
|---|---|
| Invalid event (bad name, list prop, ...) | Logged as an error and dropped. With `STRICT` (default: `DEBUG`) or inside `capture()` it raises `InvalidEvent`, which lists every bad field. |
| Network error, timeout, 5xx | Retried up to `MAX_RETRIES` times with exponential backoff and jitter. Each event keeps its idempotency key, so a retry is never counted twice. |
| `429 rate_limited` (1,000 events/min per key) | Waits for `Retry-After` and retries. |
| `401 api_key.invalid` | Logged, the batch is dropped. Not retried. |
| `422` for some events of a batch | The server rejects the whole batch, so the valid events are sent again and only the bad ones are dropped (and logged). |
| `413` batch too large | The batch is split in half and both halves are sent. |
| Thread queue full | New events are dropped, with a warning at most once a minute. |

Everything is logged under the `foxfactory_analytics` logger. Errors appear at `ERROR`,
retries at `INFO`. Route it in `LOGGING` like any other logger.

## Developing this package

These commands run in a clone of this repository, on your own machine:

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev,celery]"
```

```bash
.venv/bin/pytest
```

```bash
.venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests
```

The tests run against a small fake analytics server on localhost, so they cover the real HTTP
code. CI (`.github/workflows/tests.yml`) runs them on Python 3.10–3.14 with Django 4.2, 5.2,
6.0 and 6.1.

To release, bump `version` in `pyproject.toml` and `__version__` in
`src/foxfactory_analytics/__init__.py`, then commit and tag. The tag is what projects pin in
`requirements.txt`:

```bash
git tag v0.1.1 && git push origin main v0.1.1
```

The server API this package talks to is documented in the analytics repository's
`docs/api.md`, section "Server events, API keys and webhooks".
