from typing import Any

from wagtail import hooks

from .permissions import restrict_to_user_tenants

HIDDEN_MENU_ITEMS_FOR_TENANT_STAFF = {"reports", "settings"}


@hooks.register("construct_page_chooser_queryset")
def limit_page_chooser(pages: Any, request: Any) -> Any:
    return restrict_to_user_tenants(pages, request.user)


@hooks.register("construct_explorer_page_queryset")
def limit_explorer(parent_page: Any, pages: Any, request: Any) -> Any:
    return restrict_to_user_tenants(pages, request.user)


@hooks.register("construct_main_menu")
def hide_global_menus(request: Any, menu_items: list[Any]) -> None:
    if not request.user.is_superuser:
        menu_items[:] = [i for i in menu_items if i.name not in HIDDEN_MENU_ITEMS_FOR_TENANT_STAFF]
