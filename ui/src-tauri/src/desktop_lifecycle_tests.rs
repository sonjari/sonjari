const DESKTOP: &str = include_str!("lib.rs");

#[test]
fn desktop_exit_defers_process_exit_and_never_waits_for_the_child_on_the_event_loop() {
    let run = DESKTOP.split_once(".run(|app, event|").unwrap().1;
    assert!(run.contains("RunEvent::ExitRequested"));
    assert!(run.contains("request_desktop_exit"));
    assert!(!run.contains("stop_bundled_backend(app)"));
    assert!(!DESKTOP.contains("child.wait();"));
}

#[test]
fn desktop_open_callbacks_enqueue_the_same_window_request() {
    let callbacks = DESKTOP.split_once(".plugin(tauri_plugin_single_instance::init").unwrap().1;
    let callbacks = callbacks.split_once("let tray = tray.build(app)?;").unwrap().0;
    assert!(!callbacks.contains("focus_workspace_window("));
    assert_eq!(callbacks.matches("queue_workspace_open(").count(), 4);
}

#[test]
fn workspace_open_coalesces_concurrent_requests_and_keeps_settings_until_read() {
    let mut pending = super::WorkspaceOpenRequest::default();
    assert!(pending.enqueue(false));
    assert!(!pending.enqueue(true));
    assert!(!pending.enqueue(false));
    assert!(pending.finish(true));
    assert!(std::mem::take(&mut pending.settings));
    assert!(pending.enqueue(false));
    assert!(!pending.finish(true));
    assert!(pending.enqueue(true));
    assert!(!pending.finish(false));
}
