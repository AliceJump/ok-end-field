from __future__ import annotations

_PATCH_INSTALLED = False


def install_startup_patches():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from src.localization.wgc_frame_timing import install_wgc_frame_timing
    from src.patches.capture_backend_autostart_patch import install_capture_backend_autostart_patch
    from src.patches.cascade_dropdown_patch import install_cascade_dropdown_patch
    from src.patches.cloud_device_patch import install_cloud_device_patch
    from src.patches.combat_decision_trace_patch import install_combat_decision_trace_patch
    from src.patches.conditional_rotation_patch import install_conditional_rotation_patch
    from src.patches.config_transfer_patch import install_config_transfer_patch
    from src.patches.danger_switch_patch import install_danger_switch_patch
    from src.patches.double_spin_range_patch import install_double_spin_range_patch
    from src.patches.dynamic_config_patch import install_dynamic_config_patch
    from src.patches.endfield_theme_patch import install_endfield_theme_patch
    from src.patches.enemy_direction_recovery_patch import install_enemy_direction_recovery_patch
    from src.patches.log_upload_patch import install_log_upload_patch
    from src.patches.no_frame_task_patch import install_no_frame_task_patch
    from src.patches.ocr_text_fix_patch import install_ocr_text_fix_patch
    from src.patches.ok_qt_compat import install_ok_qt_compat
    from src.patches.pending_start_patch import install_pending_start_patch
    from src.patches.position_service_patch import install_position_service_patch
    from src.patches.process_execute_patch import install_process_execute_patch
    from src.patches.qfluent_navigation_patch import install_qfluent_navigation_patch
    from src.patches.screenshot_sidecar_patch import install_screenshot_sidecar_patch
    from src.patches.startup_window_patch import install_startup_window_patch
    from src.patches.task_config_lock_patch import install_task_config_lock_patch
    from src.patches.task_param_preview_patch import install_task_param_preview_patch
    from src.patches.timed_enemy_absence_stability_patch import install_timed_enemy_absence_stability_patch
    from src.patches.timed_team_detection_patch import install_timed_team_detection_patch
    from src.patches.win32_gdi_point_patch import install_win32_gdi_point_patch

    install_ok_qt_compat()
    install_wgc_frame_timing()
    install_no_frame_task_patch()
    install_cascade_dropdown_patch()
    install_capture_backend_autostart_patch()
    install_cloud_device_patch()
    install_enemy_direction_recovery_patch()
    install_timed_enemy_absence_stability_patch()
    install_combat_decision_trace_patch()
    install_config_transfer_patch()
    install_conditional_rotation_patch()
    install_danger_switch_patch()
    install_double_spin_range_patch()
    install_dynamic_config_patch()
    install_log_upload_patch()
    install_ocr_text_fix_patch()
    install_process_execute_patch()
    install_pending_start_patch()
    install_position_service_patch()
    install_screenshot_sidecar_patch()
    install_startup_window_patch()
    install_task_config_lock_patch()
    install_task_param_preview_patch()
    install_timed_team_detection_patch()
    install_win32_gdi_point_patch()
    install_qfluent_navigation_patch()
    install_endfield_theme_patch()
    _PATCH_INSTALLED = True
