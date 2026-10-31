import hmac
import logging
import os
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, Header, HTTPException, Query

from vinted_scraper import scrape_vinted_listings_with_stats

logger = logging.getLogger("scraper-service")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)

# Global lock: only one Chrome process at a time
_scraper_lock = threading.Lock()

_last_run = {
    "vinted": None,
    "vinted_error": None,
}

# Hard timeout: kill Chrome + scraper if it overruns
_SUBPROCESS_TIMEOUT = int(os.getenv("SUBPROCESS_TIMEOUT_SECONDS", "150"))


def run_vinted_cycle():
    if not _scraper_lock.acquire(blocking=False):
        logger.info("Skipping Vinted cycle — another scraper is already running")
        return
    proc = None
    try:
        logger.info("Starting Vinted cycle (subprocess, timeout=%ds)", _SUBPROCESS_TIMEOUT)
        proc = subprocess.Popen(
            [sys.executable, "/app/run_cycle.py"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "VINTED_POLL_TELEGRAM": "0"},
        )
        stdout, stderr = proc.communicate(timeout=_SUBPROCESS_TIMEOUT)
        if proc.returncode == 0:
            _last_run["vinted"] = datetime.now(timezone.utc).isoformat()
            _last_run["vinted_error"] = None
            logger.info("Vinted cycle completed")
            if stdout:
                logger.info("Output: %s", stdout.decode(errors="replace")[-1000:])
        else:
            error = stderr.decode(errors="replace")[-500:] if stderr else f"exit {proc.returncode}"
            _last_run["vinted_error"] = error
            logger.error("Vinted cycle failed (exit %d): %s", proc.returncode, error)
    except subprocess.TimeoutExpired:
        logger.warning("Vinted cycle timed out after %ds — killing Chrome", _SUBPROCESS_TIMEOUT)
        if proc:
            proc.kill()
            proc.communicate()
        _last_run["vinted_error"] = f"timeout after {_SUBPROCESS_TIMEOUT}s"
    except Exception as e:
        _last_run["vinted_error"] = str(e)
        logger.exception("Vinted cycle error: %s", e)
    finally:
        _scraper_lock.release()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.getenv("SEARCH_ONLY") == "1":
        logger.info("Search-only mode: personal Vinted jobs are off")
        yield
        return
    interval = int(os.getenv("VINTED_INTERVAL_MINUTES", "10"))
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        run_vinted_cycle,
        "interval",
        minutes=interval,
        id="vinted",
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    from vinted_watchlist import poll_configured
    scheduler.add_job(poll_configured, "interval", seconds=5, id="vinted-menu", max_instances=1)
    scheduler.start()
    logger.info("Scheduler started: Vinted every %d minutes", interval)
    yield
    scheduler.shutdown()


app = FastAPI(lifespan=lifespan)


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    return {
        "status": "ok",
        "utc": datetime.now(timezone.utc).isoformat(),
        "last_vinted": _last_run["vinted"],
        "vinted_error": _last_run["vinted_error"],
    }


_SEARCH_FIELDS = ("listingId", "title", "priceMinor", "currency", "url", "imageUrl", "publishedAt")


@app.get("/v1/vinted/search")
def vinted_search(
    query: str = Query(min_length=1, max_length=200),
    max_pages: int = Query(1, ge=1, le=5),
    x_api_key: str = Header(""),
):
    expected = os.getenv("SERVICE_API_KEY", "")
    if not expected or not hmac.compare_digest(x_api_key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="A valid x-api-key is required.")
    if not _scraper_lock.acquire(timeout=_SUBPROCESS_TIMEOUT):
        raise HTTPException(status_code=503, detail="Scraper busy")
    try:
        result = scrape_vinted_listings_with_stats(
            query=query,
            max_pages=max_pages,
            strict_target_only=False,
            max_price_gbp=float("inf"),
            max_item_age_hours=24,
            catalog_only=True,
        )
    except Exception as e:
        logger.exception("Vinted search failed: %s", e)
        raise HTTPException(status_code=502, detail="Vinted scrape failed") from e
    finally:
        _scraper_lock.release()
    return {"listings": [{key: item.get(key) for key in _SEARCH_FIELDS} for item in result["listings"]]}
