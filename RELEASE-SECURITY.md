# Kontrola obrazu před vydáním

Pro vytvoření ověřené lokální značky použij z důvěryhodné pracovní kopie:

    python3 tools/build_verified_image.py local/ha-codex-remote:approved --platform linux/arm64

Příkaz sestaví kandidáta, zjistí jeho nezaměnitelné Docker ID, skenuje archiv právě tohoto obrazu a až po výsledku PASS přidá schválenou značku. Existující schválená značka se při odmítnutí kandidáta nepřepíše. Pro samostatnou kontrolu přesného aktuálního obrazu lze použít:

    python3 tools/check_image.py sha256:SCHVALOVANE_ID

Scanner používá pevný digest oficiálního obrazu Trivy, běží bez Linux capabilities a dostane pouze čtecí archiv kandidáta. Nepřipojuje se Docker socket ani konfigurace, zálohy nebo profily Home Assistantu. Databáze zranitelností se stahuje do prázdné dočasné cache a chyba nebo částečný výsledek kontrolu zastaví. Výchozí pravidlo blokuje všechny kritické nálezy a všechny vysoké nálezy s dostupnou opravou. Vysoké nálezy bez opravy vypisuje k ručnímu posouzení. Chyba kontroly vrací 2, blokující nálezy vracejí 23 a úspěch vrací 0 s přesným ID. Vždy také proveď bezpečnostní kontrolu podle AGENTS.md.

Schválená značka platí pouze pro uvedené ID obrazu. Pokud Supervisor při nasazení kandidáta znovu sestaví, je potřeba po sestavení znovu zkontrolovat právě jeho nové ID před spuštěním doplňku. Při blokujícím nálezu v kandidátu ponech v provozu předchozí obraz. Ruční sestavení z UI Supervisoru samo o sobě tuto kontrolu nespouští.

Zdroje: [Trivy image](https://trivy.dev/docs/latest/references/configuration/cli/trivy_image/) · [Trivy 0.77.0](https://github.com/aquasecurity/trivy/releases/tag/v0.77.0).
