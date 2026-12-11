fn main() {
    println!("cargo:rerun-if-env-changed=SONJARI_STORE_BUILD");
    // Unpacked builds can fall back to the source icons for Windows toasts.
    // Store toasts use packaged Assets and must not embed that source path.
    if std::env::var_os("SONJARI_STORE_BUILD").is_none() {
        let manifest_dir = std::env::var("CARGO_MANIFEST_DIR").expect("Cargo sets the manifest directory");
        println!("cargo:rustc-env=SONJARI_NOTIFY_SOURCE_DIR={manifest_dir}");
    }
    println!("cargo:rerun-if-env-changed=SONJARI_STORE_PUBLIC_PDB");
    if std::env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("msvc") {
        if let Ok(path) = std::env::var("SONJARI_STORE_PUBLIC_PDB") {
            println!("cargo:rustc-link-arg-bin=alture-jarvis-hud=/PDBSTRIPPED:{path}");
        }
    }
    tauri_build::build()
}
