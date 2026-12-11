//! 확장 「허용」은 사람이 이 창에서 실제로 누른 클릭으로만 (ADR-SDK-1 · 12-03).
//! HTTP 만으로는 허용할 수 없다: 네이티브 확인 창 → 클릭에 묶인 일회용 확인표(지문만 디스크에) → 백엔드가 한 번 소비.
use serde_json::{json, Value};
use std::time::Duration;

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 63
        && id.as_bytes()[0].is_ascii_lowercase()
        && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

fn valid_version(v: &str) -> bool {
    !v.is_empty() && v.len() <= 100 && v.bytes().all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b))
}

#[tauri::command]
pub async fn extension_allow(
    window: tauri::WebviewWindow,
    extension_id: String,
    version: String,
    digest: String,
    name: String,
    english: bool,
) -> Result<Option<Value>, String> {
    if window.label() != "workspace"
        || !valid_id(&extension_id)
        || !valid_version(&version)
        || digest.len() != 64
        || !digest.bytes().all(|b| b.is_ascii_hexdigit())
    {
        return Err("human_ui_required".into());
    }
    tauri::async_runtime::spawn_blocking(move || allow(extension_id, version, digest, name, english))
        .await
        .map_err(|_| "local_io_unavailable".to_string())?
}

fn allow(id: String, version: String, digest: String, name: String, english: bool) -> Result<Option<Value>, String> {
    let boot = crate::backend_bootstrap()?;
    let url = tauri::Url::parse(&boot.base_url).map_err(|_| "human_ui_required")?;
    if url.scheme() != "http" || url.host_str() != Some("127.0.0.1") || url.path() != "/" {
        return Err("human_ui_required".into());
    }
    let shown: String = name.chars().filter(|c| !c.is_control()).take(80).collect();
    let text = if english {
        format!("Allow the extension \"{shown}\" ({id} {version})?\n\nIt will run only inside this PC's sandbox, \
                 and only this exact file fingerprint ({}…). If its files change, you will be asked again.", &digest[..12])
    } else {
        format!("확장 「{shown}」({id} {version})을 허용할까요?\n\n이 PC 의 가두개 안에서만 돌고, 지금 이 파일 지문({}…)에만 \
                 허용됩니다. 파일이 바뀌면 다시 묻습니다.", &digest[..12])
    };
    let ok = rfd::MessageDialog::new()
        .set_title("Sonjari")
        .set_description(&text)
        .set_buttons(rfd::MessageButtons::OkCancel)
        .show()
        == rfd::MessageDialogResult::Ok;
    if !ok {
        return Ok(None);
    }
    let card = format!("extension:{id}@{version}");
    let command = json!({"action": "allow", "digest": digest});
    let dir = crate::package::data_dir_from_token(&crate::token_path());
    let marker = crate::mover::click_marker(&dir, &card, &command)?;
    let ticket = marker
        .file_name()
        .and_then(|x| x.to_str())
        .and_then(|x| x.strip_prefix(".mover-click-"))
        .ok_or("human_ui_required")?
        .to_string();
    let endpoint = url.join("/v1/extensions/allow").map_err(|_| "human_ui_required")?;
    let agent = ureq::AgentBuilder::new().redirects(0).timeout(Duration::from_secs(60)).build();
    match agent
        .post(endpoint.as_str())
        .set("X-JARVIS-TOKEN", &boot.control_token)
        .set("X-Ext-Click", &ticket)
        .send_json(json!({"extension_id": id, "version": version, "digest": digest}))
    {
        Ok(res) => res.into_json().map(Some).map_err(|_| "invalid_response".into()),
        Err(ureq::Error::Status(_, res)) => {
            let problem: Value = res.into_json().unwrap_or_default();
            Err(problem["detail"].as_str().unwrap_or("not_allowable").to_string())
        }
        Err(_) => Err("local_io_unavailable".into()),
    }
}
