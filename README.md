# HA Codex Remote

Experimentální doplněk Home Assistantu pro Codex CLI, mobilní vzdálené připojení a vestavěný Chromium. Webové rozhraní používá Home Assistant Ingress a výslovný seznam povolených správců. Profil prohlížeče může mezi restarty zachovat přihlášení a otevřené karty.

- [Dokumentace doplňku a nastavení](ha_codex_remote/DOCS.md)
- [Pravidla bezpečnostní kontroly změn](SECURITY-REVIEW.md)
- [Kontrola obrazu před vydáním](RELEASE-SECURITY.md)

Přenosná konfigurace má prázdný seznam `allowed_user_ids`; pro vstup do panelu je potřeba výslovně doplnit ID povoleného správce. Čtení vybraných souborů YAML je ve výchozím stavu vypnuté. Přihlašovací údaje, profily a historie běžící instalace nejsou součástí tohoto repozitáře.

Repozitář obsahuje vývojové zdroje, nikoli schválený instalační obraz. Poslední provedená kontrola obrazu zablokovala vydání kvůli nálezům v závislostech. Před instalací sestav a zkontroluj přesný obraz podle pravidel vydání.

Licence [Apache 2.0](LICENSE).
