import { openExternalUrl } from "../backend";
import { t } from "../i18n";

export function OllamaReinstallLink() {
  return <>
    <button type="button" onClick={() => void openExternalUrl("https://ollama.com/download/OllamaSetup.exe")}>
      {t("공식 Ollama 설치 파일 받기")}
    </button>
    <small>{t("받은 설치 파일을 직접 실행하세요. 기존 Ollama를 제거할 필요는 없습니다.")}</small>
  </>;
}
