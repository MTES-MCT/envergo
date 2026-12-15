import re
from html import unescape as html_unescape

from django import template
from django.db.models import NOT_PROVIDED
from django.forms.widgets import (
    CheckboxInput,
    CheckboxSelectMultiple,
    FileInput,
    HiddenInput,
    RadioSelect,
    Select,
)
from django.template.defaultfilters import date as date_filter
from django.template.defaultfilters import stringfilter
from django.template.loader import get_template
from django.utils.dateparse import parse_datetime
from django.utils.html import escape, strip_tags, urlize
from django.utils.timezone import datetime

from envergo.utils.fields import HedgeChoiceField

register = template.Library()


@register.filter
def add_classes(field, classes):
    """Add some classes to the field widget html."""
    css_classes = field.field.widget.attrs.get("class", "").split(" ")
    all_classes = sorted(list(set(classes.split(" ")) | set(css_classes)))
    all_classes.remove("")  # Prevent unwanted space in class list
    ret = field.as_widget(attrs={"class": " ".join(all_classes)})
    return ret


@register.inclusion_tag("admin/submit_line.html", takes_context=True)
def envergo_submit_row(context):
    """Custom submit line for admin edition templates.

    We only display a single "save" button that do not leave the edit page
    afterwards.
    """
    show_save = context.get("show_save", True)

    add = context["add"]
    change = context["change"]
    is_popup = context["is_popup"]
    show_save = context.get("show_save", True)
    has_add_permission = context["has_add_permission"]
    has_change_permission = context["has_change_permission"]
    has_editable_inline_admin_formsets = context["has_editable_inline_admin_formsets"]
    can_save = (
        (has_change_permission and change)
        or (has_add_permission and add)
        or has_editable_inline_admin_formsets
    )
    can_change = has_change_permission or has_editable_inline_admin_formsets
    context.update(
        {
            "can_change": can_change,
            "show_save": show_save and can_save,
            "show_close": not (show_save and can_save),
            "show_delete_link": (
                not is_popup
                and context["has_delete_permission"]
                and change
                and context.get("show_delete", True)
            ),
        }
    )
    return context


@register.filter
def to_list(item):
    """turn a single item into a list"""
    return [item]


@register.filter
def add_string(arg1, arg2):
    """concatenate arg1 & arg2"""
    return str(arg1) + str(arg2)


@register.filter
def is_type(value, type_name):
    return type(value).__name__ == type_name


@register.filter
def get_item(dictionary, key):
    return dictionary[key]


@register.filter
def as_hidden(field):
    """Render the field as a hidden input without modifying the original widget."""
    return field.as_widget(widget=HiddenInput())


@register.filter
def get_choice_label(choices, value):
    """Return human-readable label for a given choice value."""
    return dict(choices).get(value, value)


@register.filter
def to_datetime(value):
    """Parse ISO string and return datetime.datetime or datetime.timezone"""
    return parse_datetime(value)


@register.filter
def choice_default_label(model, field_name):
    """Return the label of the default choice for a model choice field."""
    field = model._meta.get_field(field_name)
    if field.default is NOT_PROVIDED:
        default = ""
    else:
        default = field.default
    return dict(field.choices).get(default, default)


_UNSAFE_HREF_SCHEME = re.compile(r"^(javascript|data|vbscript):", re.IGNORECASE)

_A_TAG_RE = re.compile(
    r"""
        <a\s            # opening <a tag followed by a space
        [^>]*           # any attributes before href
        href\s*=\s*     # href attribute with optional whitespace around =
        ["']            # opening quote
        ([^"']*)        # capture the URL (group 1)
        ["']            # closing quote
        [^>]*>          # any attributes after href, then close tag
        (.*?)           # link text (group 2, non-greedy)
        </a>            # closing tag
    """,
    re.IGNORECASE | re.DOTALL | re.VERBOSE,
)


@register.filter(is_safe=True)
@stringfilter
def urlize_html(value, blank=True):
    """Convert URLs in text into clickable links, stripping any HTML markup.

    This filter is mainly used to parse and sanitize messages fetched from « Démarche numérique ».

    « Démarche numérique » sends messages in inconsistent formats. Sometimes html, sometimes
    markdown. We strip all tags while preserving paragraph boundaries as
    newlines (so the downstream |linebreaks filter recreates the visual
    structure), then linkify any bare URLs found in the resulting plain text.

    Existing <a> tags with safe href schemes are preserved (sanitized to keep
    only the href and link text). Unsafe schemes (javascript:, data:, …) are
    discarded entirely.

    This is a sensitive piece of code, since it's used to sanitize content that
    we get from a third party, but it must output `safe` content that will be
    integrated as-is in the page.
    """
    # Sanitize <a> tags: preserve safe links as placeholders that survive
    # strip_tags and urlize, discard links with dangerous URI schemes.
    preserved_links = []

    def _sanitize_link(match):
        """Replace an <a> tag with a placeholder (safe href) or plain text (unsafe)."""
        href = html_unescape(match.group(1))
        link_text = html_unescape(strip_tags(match.group(2)))
        if _UNSAFE_HREF_SCHEME.match(href):
            return link_text
        idx = len(preserved_links)
        preserved_links.append((href, link_text))
        return f"ENVERGOLINK{idx}END"

    text = _A_TAG_RE.sub(_sanitize_link, value)

    # Convert block-level HTML boundaries to newlines before stripping tags,
    # so paragraph structure is preserved through the |linebreaks filter.
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(
        r"</(?:p|div|h[1-6]|li|tr|blockquote)>",
        "\n\n",
        text,
        flags=re.IGNORECASE,
    )

    # Strip all remaining HTML tags (placeholders are plain text, unaffected).
    text = strip_tags(text)

    # Unescape HTML entities (e.g. &amp; → &, &nbsp; → space) so they don't
    # get double-escaped by urlize's autoescape. « Démarche numérique » sends HTML where & in URLs
    # is encoded as &amp;.
    # This must happen AFTER strip_tags, because strip_tags uses HTMLParser
    # which normalizes bare & as entity references (e.g. &element → &element;).
    text = html_unescape(text)

    # Collapse runs of multiple blank lines into a single paragraph break,
    # preventing |linebreaks from generating empty paragraphs.
    text = re.sub(r"\n(\s*\n)+", "\n\n", text)
    text = text.strip()

    # Linkify bare URLs. Placeholders are alphanumeric and won't be touched.
    result = urlize(text, nofollow=False, autoescape=True)

    # Restore preserved links as sanitized <a> tags (href + text only).
    for idx, (href, link_text) in enumerate(preserved_links):
        safe_href = escape(href)
        safe_text = escape(link_text)
        tag = f'<a href="{safe_href}">{safe_text}</a>'
        result = result.replace(f"ENVERGOLINK{idx}END", tag)

    if blank:
        result = result.replace("<a", '<a target="_blank" rel="noopener"')
    return result


@register.inclusion_tag("_truncated_comment.html")
def truncated_comment(text, uid, limit=50):
    """
    Display a truncated comment with DSFR-compatible expand/collapse.
    """
    if not text:
        return {"text": None}

    return {
        "text": text,
        "limit": limit,
        "uid": uid,
        "is_truncated": len(text) > limit,
        "head": text[:limit],
        "tail": text[limit:],
    }


@register.filter
def join_ids(objects):
    return ", ".join(str(o.id) for o in objects)


def get_field_template_name(field):
    """Determine which template to use for rendering a field wrapper.

    Returns the template path based on the widget type.
    This is for the field wrapper (label + widget + errors), not the widget itself.
    """
    widget = field.field.widget

    # A widget may declare its own wrapper template, for fields that need more
    # than the generic label + input + errors layout.
    custom_template = getattr(widget, "field_template_name", None)
    if custom_template:
        return custom_template

    # The hedge choice field is an hedge case, because it's a radio select
    # but we must use the normal field template for rendering. All the specific
    # radio code is in the widget template.
    if isinstance(widget, HedgeChoiceField):
        return "django/forms/fields/field.html"
    elif isinstance(widget, CheckboxInput):
        return "django/forms/fields/checkbox.html"
    elif isinstance(widget, RadioSelect):
        return "django/forms/fields/radio.html"
    elif isinstance(widget, CheckboxSelectMultiple):
        return "django/forms/fields/checkbox_multiple.html"
    elif isinstance(widget, FileInput):
        return "django/forms/fields/input_file.html"
    elif isinstance(widget, Select):
        return "django/forms/fields/select.html"
    else:
        return "django/forms/fields/field.html"


@register.simple_tag(takes_context=True)
def render_field(context, field, **kwargs):
    """Render a form field with the appropriate DSFR template.

    Usage:
        {% render_field form.my_field %}

    This replaces the old pattern:
        {% include '_field_snippet.html' with field=form.my_field %}
    """
    template_name = get_field_template_name(field)
    t = get_template(template_name)

    new_context = context.flatten()
    new_context.update(
        {
            "field": field,
            "nest_field_class": kwargs.get("nest_field_class", ""),
        }
    )

    return t.render(new_context)


@register.filter
def get_attr(obj, attr):
    return getattr(obj, attr)


@register.filter
def min_numeric(values):
    return min(map(float, values))


@register.filter
def classname(value):
    return type(value).__name__


@register.filter
def official_date(value):
    """Format a date as French official documents do, with "1er" for the first day."""
    return f"{official_day_and_month(value)} {value.year}"


def official_day_and_month(value):
    """Day and month as French official documents write them, e.g. "1er mars"."""
    day = "1er" if value.day == 1 else value.day
    month = date_filter(value, "F")
    return f"{day} {month}"


@register.simple_tag
def official_today():
    return official_date(datetime.now())
