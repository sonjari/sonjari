//! A workspace click authorizes exactly one local card command. Paths come from OS pickers.
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::Write;
use std::time::Duration;

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
pub enum Click {
    Choose,
    Acknowledge,
    Index {
        item_id: Option<String>,
    },
    Destination {
        selected_ids: Vec<String>,
        instructions: String,
        memory: String,
    },
    Publish {
        review_id: String,
    },
    Reveal,
}

#[tauri::command]
pub async fn mover_click(
    window: tauri::WebviewWindow,
    id: String,
    revision: u64,
    click: Click,
    english: bool,
) -> Result<Option<Value>, String> {
    if window.label() != "workspace" || id.len() != 32 || !id.bytes().all(|b| b.is_ascii_hexdigit())
    {
        return Err("human_ui_required".into());
    }
    tauri::async_runtime::spawn_blocking(move || dispatch(id, revision, click, english))
        .await
        .map_err(|_| "local_io_unavailable".to_string())?
}

fn dispatch(
    id: String,
    revision: u64,
    click: Click,
    english: bool,
) -> Result<Option<Value>, String> {
    let boot = crate::backend_bootstrap()?;
    let url = tauri::Url::parse(&boot.base_url).map_err(|_| "human_ui_required")?;
    if url.scheme() != "http"
        || url.host_str() != Some("127.0.0.1")
        || url.path() != "/"
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("human_ui_required".into());
    }
    let ask = |ko, en| {
        rfd::MessageDialog::new()
            .set_title("Sonjari")
            .set_description(if english { en } else { ko })
            .set_buttons(rfd::MessageButtons::OkCancel)
            .show()
            == rfd::MessageDialogResult::Ok
    };
    let command = match click {
        Click::Choose => {
            let Some(path) = rfd::FileDialog::new()
                .add_filter("ZIP", &["zip"])
                .pick_file()
            else {
                return Ok(None);
            };
            json!({"action":"confirm", "revision":revision, "file":path})
        }
        Click::Acknowledge => {
            if !ask("이 단계를 마쳤나요?", "Have you completed this step?") {
                return Ok(None);
            }
            json!({"action":"confirm", "revision":revision})
        }
        Click::Destination {
            selected_ids,
            instructions,
            memory,
        } => {
            let Some(path) = rfd::FileDialog::new().pick_folder() else {
                return Ok(None);
            };
            json!({"action":"review_output", "revision":revision, "destination":path,
                   "selected_ids":selected_ids, "notes":{"instructions":instructions, "memory":memory}})
        }
        Click::Publish { review_id } => {
            if !ask(
                "검토한 내용을 선택한 폴더에 저장할까요?",
                "Save the reviewed document in the selected folder?",
            ) {
                return Ok(None);
            }
            json!({"action":"confirm_output", "revision":revision, "review_id":review_id})
        }
        Click::Index {
            item_id: Some(item),
        } => json!({"action":"index", "item_id":item}),
        Click::Index { item_id: None } => json!({"action":"index"}),
        Click::Reveal => json!({"action":"reveal", "revision":revision}),
    };

    // The private data directory is excluded by the core file policy. Only a digest
    // goes to disk, never archive text, paths or credentials. The server unlinks once.
    let dir = crate::package::data_dir_from_token(&crate::token_path());
    let marker = click_marker(&dir, &id, &command)?;
    let ticket = marker
        .file_name()
        .and_then(|x| x.to_str())
        .and_then(|x| x.strip_prefix(".mover-click-"))
        .ok_or("human_ui_required")?;
    let endpoint = url
        .join(&format!("/v1/human-turns/{id}/native"))
        .map_err(|_| "human_ui_required")?;
    let agent = ureq::AgentBuilder::new()
        .redirects(0)
        .timeout(Duration::from_secs(240))
        .build();
    match agent
        .post(endpoint.as_str())
        .set("X-JARVIS-TOKEN", &boot.control_token)
        .set("X-Turn-Click", ticket)
        .send_json(command)
    {
        Ok(res) => res
            .into_json()
            .map(Some)
            .map_err(|_| "invalid_response".into()),
        Err(ureq::Error::Status(_, res)) => {
            let problem: Value = res.into_json().unwrap_or_default();
            Err(problem["detail"]
                .as_str()
                .unwrap_or("invalid_command")
                .to_string())
        }
        Err(_) => Err("local_io_unavailable".into()),
    }
}

pub(crate) fn click_marker(
    dir: &std::path::Path,
    id: &str,
    command: &Value,
) -> Result<tempfile::TempPath, String> {
    let mut marker = tempfile::Builder::new()
        .prefix(".mover-click-")
        .rand_bytes(32)
        .tempfile_in(dir)
        .map_err(|_| "human_ui_required")?;
    let mut bound = json!([id, command]);
    bound.sort_all_objects();
    let bytes = serde_json::to_vec(&bound).map_err(|_| "invalid_command")?;
    marker
        .write_all(&Sha256::digest(bytes))
        .map_err(|_| "local_io_unavailable")?;
    Ok(marker.into_temp_path())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_receipt_matches_the_python_wire_format() {
        let dir = tempfile::tempdir().unwrap();
        let command = json!({"revision":4, "action":"review_output", "selected_ids":["가"],
                             "notes":{"memory":"새 메모", "instructions":""}});
        let marker = click_marker(dir.path(), "fixture", &command).unwrap();
        let name = marker.file_name().unwrap().to_str().unwrap();
        let suffix = name.strip_prefix(".mover-click-").unwrap();
        assert_eq!(suffix.len(), 32);
        assert!(suffix.bytes().all(|c| c.is_ascii_alphanumeric()));
        assert_eq!(
            std::fs::read(&marker).unwrap(),
            vec![
                94, 250, 70, 241, 81, 171, 29, 220, 146, 255, 96, 59, 55, 43, 47, 225, 30, 130,
                146, 241, 153, 114, 182, 147, 163, 161, 240, 202, 51, 126, 53, 62
            ]
        );
        std::fs::remove_file(&marker).unwrap();
    }
}
