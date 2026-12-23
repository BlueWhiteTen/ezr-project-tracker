"""
Projects views package.
All views are imported here so urls.py can continue to use `views.function_name`
without any changes.
"""
from .utils import (
    _snap, _log_changes, _add_working_days, _handle_quoted_status_reminders,
    _log_po_event, _calc_sell_price, _initials, _next_project_number,
    _po_locked_response, _picking_locked_response, _can_edit_prices, _can_view_reports,
)
from .auth import (
    login_view, register_view, logout_view, create_superuser_once,
    password_reset_request, password_reset_done,
    password_reset_confirm, password_reset_complete,
)
from .reporting import (
    home, home_layout_save, home_layout_reset, daily_accounts_report, activity_log, week_view, crew_capacity,
    todo_widget, todo_sync, todo_add, todo_toggle, todo_edit, todo_due, todo_delete, todo_share,
    stock_valuation, stock_valuation_rate_update, goods_in_transit_add, goods_in_transit_delete, stock_valuation_items, stock_valuation_item_update, stock_valuation_export,
    monthly_summary, calendar_view, board_view, so_search,
    sales_summary, sales_summary_export,
)
from .projects import (
    project_create, project_quick_create, project_edit, project_delete, project_bin, project_restore, project_purge,
    project_data, project_quick_status, project_payment_method, project_add_comment,
    project_manual_po_add, project_manual_po_update, project_manual_po_delete, project_toggle_blocked,
    project_presence, project_presence_leave, project_files_page, project_survey_page, project_duplicate, bulk_status_update,
    save_dashboard_filters, dashboard, dashboard_show_completed, add_comment_with_tags,
    projects_search, project_address_save,
)
from .reminders import (
    reminder_add, reminder_delete, reminder_dismiss, reminders_state, reminders_list, check_reminders,
)
from .customers import (
    customer_autocomplete, customer_history, customer_list, customer_import, customer_address_import,
    customer_contact_add, customer_contact_update, customer_contact_delete,
    customer_note_add, customer_note_delete,
    customer_delivery_address_add, customer_delivery_address_update, customer_delivery_address_delete,
    customer_detail, customer_create, customer_delete,
    customer_branches, customer_set_parent, customer_merge,
)
from .suppliers import (
    supplier_list, supplier_import, supplier_address_import, supplier_detail,
    supplier_contact_add, supplier_contact_update, supplier_contact_delete,
    supplier_create, supplier_delete, supplier_api_list,
    supplier_documents, supplier_document_download, supplier_document_delete,
)
from .purchasing import (
    po_list, po_detail, po_print, po_create, po_update,
    po_cancel, po_lock, po_unlock, po_line_add, po_line_update,
    po_line_delete, po_receive, po_receive_partial, po_unreceive,
    delivery_phase_add, delivery_phase_update, delivery_phase_delete,
    project_search,
)
from .messaging import (
    notification_count, pulse, notifications_view, notification_dismiss, notification_list, notifications_mark_read, inbox, chat_widget, conversation_poll, conversation_older,
    conversation, team_chat, team_chat_poll, message_photo, team_message_photo, message_react, team_message_react,
    message_delete, team_message_delete,
)
from .feedback import feedback_list, feedback_add, feedback_update
from .staff import (
    staff_directory, staff_profile, get_bank_holidays,
    leave_overview, leave_add, leave_delete,
)
from .costing import (
    project_cost, project_cost_save, project_cost_commit, cost_line_add, cost_line_delete, cost_clear_lines, cost_lines_reorder,
    cost_line_update, material_price_update, cost_option_add, project_cost_stock_reference,
    cost_option_delete, cost_option_accept, cost_option_rename, project_cost_refresh_prices,
    project_cost_print, product_toggle_active, cost_accessory_toggle,
    cost_accessory_override, cost_extras_save, cost_wall_fixings_save,
    generate_picking_reference, calc_in_hang_price, trimline_component_prices,
    calc_frame_price, calc_shelf_price, fitting_crew_api, satisfaction_note,
)
from .picking import (
    picking_list_view, picking_list_create, picking_list_save,
    picking_item_add, picking_item_delete, picking_item_toggle,
    picking_status, picking_item_add_ns, picking_allocate,
    picking_deallocate, picking_item_add_msg, template_list,
    template_detail, template_create, template_duplicate,
    template_import_excel, picking_apply_template, picking_list_print,
    picking_item_qty, picking_from_costing, picking_from_costing_save,
    picking_fitting_notes, picking_fitting_notes_pdf, picking_list_delete, picking_list_clear,
)
from .quotes import (
    customer_quote, quote_refresh_price, proforma_invoice,
    quote_generate_link, quote_public_view, quote_public_accept,
    quote_photo_attach, quote_attached_photo_update,
    quote_attached_photo_delete, quote_attached_photo_file,
    quote_photos_list, quote_photo_upload, quote_photo_update,
    quote_photo_delete, quote_photo_file,
)
from .photos import (
    install_report, delete_report_photo, delete_satisfaction_note,
    report_photo_upload, report_sat_upload, report_photo_file,
    photo_library, photo_library_project, satisfaction_note_file,
    photo_library_latest, photo_library_project_zip, photo_library_bulk, photo_library_delete_folder,
    fitting_notes_list, fitting_note_upload, fitting_note_delete,
    fitting_note_update, fitting_note_download,
    survey_photos, survey_photo_file, survey_photo_delete,
    report_photo_thumb, survey_photo_thumb,
)
from .photo_tags import (
    bulk_photos, bulk_photo_upload, bulk_photo_file, bulk_photo_thumb, bulk_photos_parts, bulk_photos_zip,
    bulk_photos_action, photo_categories_settings, photo_categories_save,
)
from .stock import (
    project_documents, document_download, document_delete, document_update,
    stock_list, product_search_api, stock_activity, stock_price_history, stock_adjust, stock_import, stock_create, stock_print, stock_bulk_category,
    stock_draft_pos_preview, stock_draft_pos_generate,
)
from .pdf import (
    po_pdf, picking_list_pdf, proforma_pdf,
)
from .price_list import (
    price_list, price_list_update, _seed_price_list,
    ls_component_prices, ls_frame_cost, ls_calc_frame_price, ls_calc_shelf_price,
    ls_calc_trolley_price,
)

from .pwa import service_worker, offline
from .fitter import (fitter_submission_delete, fitter_link_info, fitter_link_create, fitter_link_revoke, fitter_clear_flag, fitter_page,
                     fitter_photo_upload, fitter_photo_thumb, fitter_photo_delete, fitter_submit, fitter_file)
from .fitting_job import (fitting_steps_save, fitting_note_hide, fitting_note_unhide, fitting_file_upload,
                          fitting_file_delete, fitting_file_download)

from .pins import pin_toggle, project_activity
from .calendar_events import calendar_event_save, calendar_event_delete

from .crm import (
    project_people, crm_search, project_people_add, project_people_remove,
    crm_contacts, crm_person, crm_company, crm_roles, crm_roles_save, crm_note_add, crm_note_delete, crm_person_create, crm_company_create, crm_export,
)
from .install_checklist_views import install_checklist_save
from .crm_email import crm_email_upload, crm_pending_confirm, crm_pending_discard
from .project_emails import project_emails, project_email_upload, project_email_attachment, project_email_delete, project_email_resolve, project_email_detail, project_people_email_drop
from .tidy import tidy_page, tidy_count, tidy_dismiss, crm_person_merge
