import ipaddress
import logging
from datetime import timedelta

import dns.exception
import dns.resolver
import dns.reversename
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from envergo.analytics.models import Event
from envergo.users.models import GuhRole
from envergo.utils.urls import extract_mtm_params, update_qs

logger = logging.getLogger(__name__)

# The lookup runs while the page renders, so keep it short
REVERSE_DNS_TIMEOUT = 3


def is_request_from_a_bot(request):
    """Check that the requests comes certain domains identified as bots.

    We perform a reverse dns lookup of the user agent ip, and compare it
    against known domain origin for bots.

    """

    bot_domains = [
        "googlebot.com",
        "search.msn.com",
        "search.qwant.com",
        "amazonaws.com",  # Trello preview bot, among others
        "vultrusercontent.com",  # Updown.io
        "compute.outscale.com",  # Mattermost
    ]

    request_ip = request.META.get("HTTP_X_REAL_IP", None)
    if request_ip is None:
        return False

    try:
        ipaddress.ip_address(request_ip)
    except ValueError:
        return False

    host = find_host_name(request_ip)
    if host is None:
        return False

    logger.info("Request from ip %s, found matching domain %r", request_ip, host)

    return any(
        host == bot_domain or host.endswith(f".{bot_domain}")
        for bot_domain in bot_domains
    )


def find_host_name(ip):
    """Return the host name of the ip through a reverse dns lookup, or None."""
    try:
        answer = dns.resolver.resolve(
            dns.reversename.from_address(ip), "PTR", lifetime=REVERSE_DNS_TIMEOUT
        )
    except dns.exception.DNSException:
        return None

    return str(answer[0]).rstrip(".")


def log_event(category, event, request, **kwargs):
    visitor_id = request.COOKIES.get(settings.VISITOR_COOKIE_NAME, "")
    log_event_raw(category, event, visitor_id, request.user, request.site, **kwargs)


def log_event_raw(category, event, visitor_id, user, site, **kwargs):
    if visitor_id and not user.is_staff:
        unique_id = None
        if user.is_authenticated and user.access_haie:
            try:
                unique_id = user.get_unique_hash()
            except ImproperlyConfigured as e:
                logger.error(f"No `unique_id` is set to event: {e}")
        Event.objects.create(
            category=category,
            event=event,
            session_key=visitor_id,
            unique_id=unique_id,
            metadata=kwargs,
            site=site,
        )


def set_visitor_id_cookie(response, value):
    """Set the unique visitor id cookie with correct lifetime.

    This visitor id is used for analytics purposes only and therefore does not require httponly.
    This way it can be read by the JS in frontend, e.g. for tracking when backend is down.
    """

    # CNIL's recommendation for tracking cookie lifetime = 13 months
    lifetime = timedelta(days=30 * 13)
    response.set_cookie(
        settings.VISITOR_COOKIE_NAME,
        value,
        max_age=lifetime.total_seconds(),
        domain=settings.SESSION_COOKIE_DOMAIN,
        path=settings.SESSION_COOKIE_PATH,
        secure=settings.SESSION_COOKIE_SECURE or None,
        httponly=False,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )


def extract_matomo_url_from_request(request):
    """Extract bare urls with matomo params from request."""
    bare_url = request.build_absolute_uri(request.path)
    return update_url_with_matomo_params(bare_url, request)


def update_url_with_matomo_params(url, request):
    """Add matomo params from request querystring to a given url."""

    current_url = request.build_absolute_uri()
    params = extract_mtm_params(current_url)
    is_edit = bool(request.GET.get("edit", False))
    if is_edit:
        params["edit"] = "true"
    project_reference = bool(request.GET.get("project_reference", None))
    if project_reference:
        params["alternative"] = "true"

    return update_qs(url, params)


def get_matomo_tags(request):
    return {k: v for k, v in request.session.items() if k.startswith("mtm_")}


def get_user_type(user):
    """Return the GUH business role of the user.

    Delegates to User.guh_role (single source of truth for the typology):
    administrator / coordinator / instructor / guest / anonymous.
    """
    if not user or not user.is_authenticated:
        return GuhRole.ANONYMOUS
    return user.guh_role
