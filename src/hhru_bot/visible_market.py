import json
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qsl
from .home_metrics import MARKERS, parse
from .visible_salary import aggregate
from .search import sel

BUTTON='a[data-qa="applicant-index-search-all-results-button"][role="button"]'


def link(page,home):
    if not home.get('recommended'):return None
    markers=page.evaluate(MARKERS)
    if False in markers or parse(markers)['recommended']!=home['recommended']:return None
    btn=page.locator(BUTTON).filter(visible=True)
    if btn.count()!=1:return None
    url=btn.evaluate('a=>a.href',timeout=1500)
    u=urlsplit(url)
    pairs=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
    params=dict(pairs)
    if (u.scheme!='https' or u.netloc!='hh.ru' or u.path!='/search/vacancy' or u.fragment
        or len(pairs)!=3 or set(params)!={'resume','hhtmFromLabel','hhtmFrom'}
        or params['hhtmFromLabel']!='tab_byResume' or params['hhtmFrom']!='main'
        or not re.fullmatch('[a-zA-Z0-9_-]{1,128}',params['resume'])):
        return None
    return url


def results(page,safe,stop):
    cards=page.locator(sel.VACANCY_CARD).filter(visible=True)
    end=time.monotonic()+18
    prev=0
    while True:
        safe()
        n=cards.count()
        if n>0 and n==prev:break
        if time.monotonic()>end:stop('no_stable_card_list')
        prev=n
        page.wait_for_timeout(700)
    rows=cards.evaluate_all("""(cards,selector)=>cards.map(card=>{
      const visible=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getClientRects().length;
      const links=Array.from(card.querySelectorAll(selector)).filter(visible);
      if(links.length!==1)return null;
      const u=new URL(links[0].href);
      if(u.protocol!=='https:'||!(u.hostname==='hh.ru'||u.hostname.endsWith('.hh.ru')))return null;
      const units=[...card.querySelectorAll('data[value]')].filter(e=>visible(e)&&/^[A-Z]{3}$/.test(e.value));
      const span=units.length===1?units[0].closest('span'):null;
      const marker=span?{text:span.innerText,currency:units[0].value,
        numbers:[...span.querySelectorAll('data[value]')].filter(e=>visible(e)&&/^[0-9]+$/.test(e.value)).map(e=>Number(e.value))}
        :units.length?{text:'',currency:'',numbers:[]}:null;
      const lines=card.innerText.split(String.fromCharCode(10)).filter(t=>/[₽€₸]|RUB|USD|EUR|KZT|BYN/.test(t));
      return [u.href,lines.join(String.fromCharCode(10)),marker];
    })""",sel.VACANCY_CARD_TITLE_LINK)
    parsed=[]
    for row in rows:
        if not row or not (match:=re.fullmatch(r'/vacancy/([0-9]+)/?',urlsplit(row[0]).path)):stop('ambiguous_vacancy')
        parsed.append((match[1],row[1],(),row[2],row[0]))
    nav=page.evaluate("""()=>{
     const show=e=>e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&e.getClientRects().length;
     const nodes=[...document.querySelectorAll('[data-qa="pager-next"],a[rel="next"]')].filter(show);
     const links=[...new Set(nodes.map(n=>n.matches('a[href]')?n:n.querySelector('a[href]')).filter(n=>n&&show(n)&&!n.closest('[aria-disabled="true"]')).map(n=>n.href))];
     const pages=[...document.querySelectorAll('a[data-qa="pager-page"][href]')].filter(show).map(a=>[a.innerText.trim(),a.href]);
     return {links,pages,next_control:nodes.length};
    }""")
    safe()
    return parsed,nav


def advance(nav,number,initial):
    links=nav['links']
    numbered={url for label,url in nav.get('pages',()) if label==str(number+1)}
    if links and numbered and set(links)!=numbered:
        raise ValueError('conflicting_pagination')
    if not links:
        links=list(numbered)
    if not links:return None
    if len(links)!=1:raise ValueError('ambiguous_pagination')
    u=urlsplit(links[0])
    pairs=parse_qsl(u.query,keep_blank_values=True,strict_parsing=True)
    params=dict(pairs)
    origin=dict(parse_qsl(urlsplit(initial).query))
    if (u.scheme!='https' or u.netloc!='hh.ru' or u.path!='/search/vacancy' or u.fragment or
            params.get('page')!=str(number) or params.get('resume')!=origin.get('resume')
            or len(pairs)!=len(params) or any(k.lower() in ('action','token','redirect','apply','save') for k,v in pairs)):
        raise ValueError('unconfirmed_next_route')
    return links[0]



LOG = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class MarketCoverageError(ValueError):
    """Unsafe/ambiguous page evidence: no aggregate may be returned."""
    def __init__(self, reason, coverage):
        super().__init__(reason)
        self.coverage = coverage


def scan_pages(expected, initial, read, max_pages, diagnostic=None):
    """Aggregate only observed cards and follow at most one validated next route.

    The homepage figure is a snapshot, not an instruction to stop or a proof of
    completion. A verified sequential link may be followed within the existing
    page bound even when the advertised count has been reached. No retries,
    guessed URLs, extra reads for totals, or recovery after a guarded failure.
    """
    if type(max_pages) is not int or not 1 <= max_pages <= 20:
        raise ValueError('invalid_limit')
    return _scan(expected, initial, read, max_pages, diagnostic)


def _scan(expected, initial, read, max_pages, diagnostic):
    started = time.monotonic()
    started_utc = utc_now()
    sizes = []
    observed_times = []
    expected_by_page = []
    next_by_page = []
    next_present_by_page = []
    next_control_by_page = []
    seen = set()
    rows = []
    visited_urls = set()
    anomalies = []

    def note(reason):
        if reason not in anomalies:
            anomalies.append(reason)

    def finish(status, reason):
        # No URL, vacancy/resume/account identifier, text, salary or exception
        # detail can enter this diagnostic. Only counts, flags, fixed codes
        # and timestamps. A caller may persist it alongside its guarded result.
        record = dict(
            status=status, reason=reason, anomalies=list(anomalies),
            expected_initial=expected if type(expected) is int and expected >= 0 else None,
            expected_final=expected_by_page[-1] if expected_by_page else None,
            expected_by_page=list(expected_by_page),
            raw_count=sum(sizes), unique_count=len(seen),
            duplicate_count=sum(sizes)-len(seen),
            page_sizes=list(sizes),
            validated_next_by_page=list(next_by_page),
            next_present_by_page=list(next_present_by_page),
            next_control_by_page=list(next_control_by_page),
            next_present=next_present_by_page[-1] if next_present_by_page else None,
            validated_next=next_by_page[-1] if next_by_page else None,
            page_observed_utc=list(observed_times),
            started_utc=started_utc, observed_utc=utc_now(),
            elapsed_ms=round((time.monotonic()-started)*1000),
        )
        log = LOG.info if status == 'complete' else LOG.warning
        log('market_coverage %s', json.dumps(record, sort_keys=True))
        if diagnostic is not None:
            try:
                diagnostic(dict(record))
            except Exception:
                # A logging sink must never mask the original guarded failure.
                LOG.warning('market_coverage_sink_failed')
        return record

    def stop(reason):
        raise MarketCoverageError(reason, finish('unknown', reason))

    if type(expected) is not int or expected <= 0 or not initial:
        stop('no_selected_link')
    url = initial
    while url and len(sizes) < max_pages:
        if url in visited_urls:
            stop('repeated_route')
        visited_urls.add(url)
        try:
            cards, nav = read(url, results)
        except Exception:
            # Authorization, transport and protective parser failures stay
            # failures. Never turn a blocked read into a plausible sample.
            finish('unknown', 'guarded_read_failed')
            raise

        # Validate shape and identities before counting. A failed parse is
        # unknown, not zero recommendations.
        if (not isinstance(cards, (list, tuple)) or not cards or
                any(not isinstance(row, (list, tuple)) or len(row) < 4
                    or not isinstance(row[0], str) or not re.fullmatch(r'[0-9]{1,20}', row[0])
                    for row in cards)):
            stop('invalid_card_evidence')
        page_keys = {row[0] for row in cards}
        fresh = page_keys - seen
        sizes.append(len(cards))
        observed_times.append(utc_now())
        # Optional already-observed total from the guarded adapter. The
        # existing results() does not observe a total, so it remains None.
        # Never reload the homepage or invent an unverified DOM selector.
        expected_page = nav.get('expected_count') if isinstance(nav, dict) else None
        if expected_page is not None and (type(expected_page) is not int or expected_page < 0):
            expected_page = None
            note('invalid_counter_evidence')
        expected_by_page.append(expected_page)
        if expected_page is not None and expected_page != expected:
            note('counter_changed')

        seen.update(page_keys)
        if len(cards) != len(page_keys) or fresh != page_keys:
            note('duplicate_cards')
        if not isinstance(nav, dict):
            next_by_page.append(None)
            next_present_by_page.append(None)
            next_control_by_page.append(None)
            stop('invalid_pagination_evidence')
        controls = nav.get('next_control')
        links, pages = nav.get('links'), nav.get('pages')
        if type(controls) is not int or controls < 0:
            next_by_page.append(None)
            next_present_by_page.append(None)
            next_control_by_page.append(None)
            stop('invalid_pagination_evidence')
        next_control_by_page.append(bool(controls))
        if (not isinstance(links, (list, tuple)) or not all(isinstance(v, str) for v in links)
                or not isinstance(pages, (list, tuple)) or
                not all(isinstance(v, (list, tuple)) and len(v) == 2 and
                        all(isinstance(item, str) for item in v) for v in pages)):
            next_by_page.append(None)
            next_present_by_page.append(True if controls else None)
            stop('invalid_pagination_evidence')
        candidate_present = bool(controls or links or
                                 any(label == str(len(sizes)+1) for label, _ in pages))
        next_present_by_page.append(candidate_present)
        if not fresh:
            next_by_page.append(None)
            stop('repeated_page')
        # Advance only through the pre-existing validated page/resume guard.
        # Never record the candidate URL itself in diagnostics.
        try:
            next_url = advance(nav, len(sizes), initial)
        except (ValueError, KeyError, TypeError):
            next_by_page.append(None)
            stop('unconfirmed_next_route')
        next_by_page.append(bool(next_url))
        if next_url in visited_urls:
            stop('repeated_route')
        if len(seen) >= expected and next_url:
            # The counter and the visible navigation disagree. The visible
            # sequential route is still ordinary pagination; record the
            # discrepancy, continue only within the configured bound, and
            # never claim a complete set for this scan.
            note('next_at_or_above_expected')
        rows.extend(row[:4] for row in cards)
        url = next_url

    if url:
        note('page_limit')
    elif next_control_by_page[-1]:
        note('unconfirmed_end')
    if len(seen) != expected:
        note('count_mismatch')

    # Full coverage requires a terminal page, exact initial count, no repeated
    # identities and no evidence of a changing or inconsistent counter.
    complete = not url and not next_control_by_page[-1] and not anomalies
    try:
        sample = aggregate(rows)
    except (ValueError, KeyError, TypeError):
        # Inconsistent evidence for the same vacancy is protective/unknown.
        stop('conflicting_card_evidence')
    status = 'complete' if complete else 'partial'
    coverage = finish(status, 'complete' if complete else anomalies[0])
    return dict(sample, complete=complete, page_sizes=sizes,
                homepage_count=expected, coverage=coverage)


def recommendations(home, read, max_pages=3, diagnostic=None):
    """read(url, results) performs guarded navigation in the verified context.

    The optional callback receives aggregate-only coverage evidence, including
    failed/partial scans. It cannot authorize further network reads.
    """
    if type(max_pages) is not int or not 1 <= max_pages <= 20:
        raise ValueError('invalid_limit')
    metrics = parse(home.evaluate(MARKERS))
    initial = link(home, metrics)
    return scan_pages(metrics['recommended'], initial, read, max_pages, diagnostic)

def native_sample(expected, initial, guarded_read, started_utc, diagnostic=None):
    """Existing native read callback returns a guarded probe result, never a URL guess."""
    if type(expected) is not int or expected <= 0 or not initial:
        raise ValueError("invalid_native_scope")

    class GuardStop(Exception):
        pass

    def read_page(url, reader):
        result = guarded_read(url, reader)
        if "stop" in result:
            raise GuardStop(result["stop"])
        return result["value"]

    try:
        sample = _scan(expected, initial, read_page, min(expected, 100), diagnostic)
    except GuardStop as exc:
        return dict(stage="market", stop=exc.args[0])
    except MarketCoverageError as exc:
        return dict(stage="market", stop=exc.args[0])
    coverage = sample["coverage"]
    sample.update(started_utc=started_utc, observed_utc=coverage["observed_utc"],
                  end="count_match" if sample["complete"] else coverage["reason"])
    return dict(sample=sample, pages=len(sample["page_sizes"]),
                observed_utc=sample["observed_utc"], started_utc=started_utc,
                state="verified")


def native_collect(ctx, url, probe, home, read):
    """Native entry point with the existing guarded read and saved-search contract."""
    started = utc_now()
    expected = home.get("count")
    saved = saved_time = None
    if home.get("favorites"):
        from .visible_searches import favorites
        result = read(ctx, home["favorites"], favorites, probe)
        if "stop" in result:
            return dict(stage="saved_searches", stop=result["stop"])
        saved = result.get("value", {}).get("visible_saved")
        saved_time = result.get("value", {}).get("observed_utc")
    if not url or type(expected) is not int or expected <= 0:
        out = dict(state="no_verified_link", observed_utc=utc_now(), started_utc=started, pages=0)
    else:
        def guarded(destination, reader):
            return read(ctx, destination, reader, probe)
        out = native_sample(expected, url, guarded, started)
        if "stop" in out:
            return out
    return dict(out, saved_visible=saved, saved_observed_utc=saved_time)
