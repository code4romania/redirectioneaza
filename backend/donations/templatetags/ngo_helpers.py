# templatetags/ngo_helpers.py
from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString

register = template.Library()


@register.simple_tag
def ngo_link(name: str, website: str | None = None) -> SafeString:
    if website:
        return format_html(
            '<a href="{}" target="_blank" class="hover:text-amber-400" rel="noopener"><strong>{}</strong></a>',
            website,
            name,
        )
    
    return format_html("<strong>{}</strong>", name)