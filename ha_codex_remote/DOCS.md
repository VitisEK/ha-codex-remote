# HA Codex Remote · 0.1.0 (experimentální)

Vlastní doplněk pro HA OS / Supervised, který používá **oficiální Codex CLI a nativní vzdálené připojení v mobilní aplikaci ChatGPT**. Obsahuje i lokální Chromium s možností živého obrazu a ovládání přes Playwright MCP.

Nejde o oficiální doplněk OpenAI. Vzdálené připojení CLI na Linuxu je experimentální. Příkazy existují, ale úspěšné spárování mobilní aplikace na konkrétní instalaci musí být ověřeno. Viz [dokumentace CLI](https://learn.chatgpt.com/docs/developer-commands) a [hlášená chyba Androidu](https://github.com/openai/codex/issues/60348).

## Instalace na HA OS

1. Vytvoř zálohu konfigurace HA.
2. Rozbal archiv a zkopíruj pouze složku `ha_codex_remote` do složky lokálních doplňků `/addons/` (např. přes Samba). Musí vzniknout `/addons/ha_codex_remote/config.yaml`.
3. Otevři Nastavení → Aplikace / Doplňky → Obchod s doplňky, obnov obchod a v sekci lokálních doplňků najdi HA Codex Remote.
4. Nainstaluj jej, spusť a zapni zobrazení v postranním panelu. První sestavení může být delší, stahuje se Chromium a další závislosti.
5. Otevři panel **Codex Remote** → Terminál.

## Přihlášení a párování

```bash
codex login --device-auth
codex login status
codex remote-control start
codex remote-control pair
```

Pokud je přihlášení kódem zakázané, ověř v zabezpečení svého účtu ChatGPT, zda jde aktivovat device code authentication. V telefonu otevři Codex / Remote, přidej počítač a zadej čerstvý párovací kód. Použij stejný účet a případně pracovní prostor. Kód nikomu neposílej.

Automatické spouštění běží po přihlášení. Stav „Spuštění proběhlo“ neznamená potvrzenou registraci telefonu. Případná chyba párování může být na straně oficiálního klienta; doplněk neimplementuje náhradní protokol ani nevyžaduje otevření portu z internetu.

## Přístup a prohlížeč

- Ingress zpřístupňuje panel, terminál, prohlížeč a párování pouze správcům Home Assistantu uvedeným v seznamu `allowed_user_ids`. Prázdný seznam zakáže přístup všem. ID uživatele lze získat ve Správě uživatelů v Home Assistantu.
- Codex pracuje ve vlastním adresáři `/data/agent-user/workspace`. Terminál komunikuje s nginx přes unixový socket. Přístup ke kopiím konfigurace je ve výchozím stavu vypnutý.
- Chromium běží se zapnutým sandboxem. Playwright ovládá stejný prohlížeč jako panel Prohlížeč. Pro práci v Home Assistantu použij účet s potřebnými oprávněními.
- S volbou `browser_persistent_profile: true` se profil ukládá mezi restarty a Chromium obnoví karty. Platnost přihlášení nadále řídí jednotlivé weby.

## Konfigurace

```yaml
remote_auto_start: true
config_read_enabled: false
config_read_files: []
allowed_user_ids: []
browser_mode: desktop
browser_persistent_profile: true
browser_width: 1440
browser_height: 900
browser_start_url: about:blank
```

Režimy prohlížeče: `desktop` (živý obraz), `headless` (bez živého obrazu), `disabled` (vypnuto). Po změně voleb aplikaci restartuj. Citlivé soubory Codexu a profil prohlížeče jsou vyjmuté ze zálohy doplňku.

## Čtení vybraných konfigurací Home Assistantu

Supervisor vždy připojuje celou konfiguraci pouze pro čtení do `/run/ha-config-private/source`. I při vypnutém exportu ji může číst root doplňku. Codex, terminál a Chromium k tomuto adresáři přímý přístup nemají.

Před zapnutím zkontroluj obsah vybraných souborů. **Kopie obsahují původní text včetně případných hesel a tokenů.** Codex je může předat modelu a mohou je číst také terminál a spárované relace. Doplněk nevyhodnocuje odkazy `!include` ani `!secret`.

Pro zpřístupnění například dvou souborů nastav a restartuj doplněk.

```yaml
config_read_enabled: true
config_read_files:
  - automations.yaml
  - scripts.yaml
```

Povolené jsou pouze přesné názvy `configuration.yaml`, `automations.yaml`, `scripts.yaml`, `scenes.yaml`, `groups.yaml` a `customize.yaml`, každý nejvýše jednou. Soubor musí být běžný, bez symbolických či dalších pevných odkazů, do 2 MiB včetně. Při chybě výběru nebo kopírování se doplněk nespustí a nezveřejní částečnou sadu.

Kopie v `/run/ha-codex/config-read` jsou jen pro čtení. Změny originálů se projeví po restartu doplňku. Zápis zpět není podporován. Po nastavení `config_read_enabled: false` nebo vyprázdnění seznamu restart odstraní export. Dříve pořízené další kopie a již sdílený obsah tím neodvoláš.


## Ochrana procesů a párování

Doplněk nastavuje NoNewPrivs a zděděný filtr seccomp před spuštěním tini. Kontrola při startu zahrnuje strom služeb včetně koordinátoru a nginx. Chromium má nadále vlastní sandbox. Ochrana nenahrazuje AppArmor ani profil seccomp nastavený Dockerem pro celý kontejner.

Panel povoluje nejvýše jeden rozpracovaný požadavek na vydání párovacího kódu a jeden nový pokus za 30 sekund. Existující mobilní relace mohou dál fungovat. Odkaz **Historie párování** je dostupný povoleným správcům. Historie uchovává nejvýše 100 událostí s časem, ověřeným ID uživatele a výsledkem. Zůstává mezi restarty a je vyjmutá ze záloh doplňku. Vydání kódu samo o sobě neznamená úspěšné spárování telefonu. Ruční příkaz Codexu z terminálu tuto historii a limit nepoužívá.
