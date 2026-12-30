# Flow (Linux) — KVM Multi-PC na Rede Local

Port nativo em Python para **Linux (Ubuntu, Debian, Linux Mint e derivados)** do **Flow** — arquitetura **Host + múltiplos Clientes** interoperável com **Windows, Linux e Android** na mesma rede local:

- **Mouse e Teclado compartilhados (`Input (Telas)`):** o **Host** controla os **Clientes** como monitores extras, com grade configurável **3×6** e detecção automática de múltiplos monitores.
  - **Cliente Linux:** injeção de baixa latência via **XTest** no X11 e fallback/Wayland via **UInput** (`/dev/uinput`) com dispositivos virtuais dedicados (teclado, ponteiro absoluto e mouse relativo).
  - **Host Linux:** captura global de eventos via **`evdev`** (`/dev/input/event*`).
- **Atalhos (`Atalhos` / Hotkeys):** crie atalhos com qualquer tecla do teclado (`A–Z`, `0–9`, `F1–F24`, numpad e mídia), botões do mouse (`MOUSE3`–`MOUSE5`) ou combos de modificadores (`Alt+Shift`, `Ctrl+Shift`), com filtro opcional por tela:
  - Disparar teclas/combos ou botões de mouse (`pressionar`, `soltar` ou `pressionar e soltar`).
  - `Mude para tela` — teleporta mouse e teclado diretamente para o Host ou Cliente escolhido.
  - `Travar cursor na tela` (`alternar` / `ativar` / `desativar`).
- **Áudio Loopback e Reprodução (`Audio`):** streaming PCM em tempo real (`Clientes → Host`) usando **PipeWire / PulseAudio** (`parec`, `pacat`, `pactl`), com controle individual de **volume (0–100%)** e **mute ao vivo**.
- **Área de transferência criptografada (`Clipboarding`):** sincronização automática de **texto, imagens e arquivos/pastas** entre Host e Clientes (X11 via `xclip` e Wayland via `wl-clipboard`), protegida com **X25519 + HKDF-SHA256 + AES-256-GCM** e controle individual por cliente.
- **Visual Paroni System:** interface moderna em `pywebview` (WebKitGTK), tema **Dark / Light**, suporte a **English**, **Português (BR)** e **Español**, ícones dinâmicos por estado (Ativo, Desligado, Cursor Travado), bandeja nativa (`AyatanaAppIndicator3` / `Gtk.StatusIcon`), instância única e auto-updater para releases `.deb`.

---

## Instalação rápida (`.deb` — Ubuntu / Debian / Linux Mint)

Baixe o pacote `Flow-Setup-v1.6.3-linux.deb` nas [Releases](https://github.com/RafaelParoni/Flow/releases) e instale com:

```bash
sudo apt install ./Flow-Setup-v1.6.3-linux.deb
```

O pacote `.deb` (~400 KB) instala automaticamente:
- As dependências de sistema via `apt` (`WebKitGTK`, `GTK 3`, `XTest`, `xclip`, `pulseaudio-utils`, `evdev`, `cryptography`, `Pillow`).
- O comando `flow` em `/usr/bin/flow` e o atalho no menu de aplicativos.
- A regra `udev` (`/etc/udev/rules.d/99-flow-uinput.rules`) e adiciona seu usuário ao grupo `input`.

> **Importante:** após a primeira instalação, faça **logout e login novamente** (ou reinicie) para que a permissão do grupo `input` entre em vigor.

---

## Rodando a partir do código-fonte

### 1. Instalar dependências de sistema

```bash
sudo apt update
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
  gir1.2-ayatanaappindicator3-0.1 libx11-6 libxtst6 x11-xserver-utils \
  xclip wl-clipboard pulseaudio-utils python3-venv
```

### 2. Permissão de input (necessária para UInput / Host evdev)

```bash
sudo usermod -aG input $USER
```
*(Faça logout/login após rodar o comando acima.)*

### 3. Criar ambiente virtual e instalar dependências Python

Use `--system-site-packages` para reutilizar `PyGObject` (`gi`) e `WebKitGTK` do sistema (compatível com PEP 668):

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r requirements-linux.txt
```

### 4. Executar

```bash
python3 main.py
```

---

## Gerando o pacote `.deb` localmente

```bash
chmod +x build-linux.sh
./build-linux.sh
```

O instalador será gerado em `Output/Flow-Setup-v<versão>-linux.deb`.

---

## Como usar

1. No computador principal, selecione **Host** (e abra **Configuração do servidor** para ajustar a grade **Input (Telas)**, **Atalhos**, **Audio** ou **Clipboarding** por cliente).
2. Nos demais dispositivos (Linux, Windows ou Android), selecione **Cliente**, escolha o Host descoberto na LAN (ou digite o IP) e clique em **Iniciar**.
3. Fechar a janela pelo `×` mantém o Flow rodando na bandeja; clicar no ícone do Flow novamente traz a janela de volta.

### Opções via linha de comando (CLI)

```bash
# Modo terminal (sem interface gráfica)
flow --cli

# Iniciar direto como Host
flow --cli --role host

# Iniciar direto como Cliente conectando a um IP
flow --cli --role client --host 192.168.1.50

# Desativar áudio ou inputs
flow --cli --no-audio
flow --cli --no-input

# Host enviando movimento relativo (jogos/apps 3D)
flow --cli --role host --relative-mouse
```

---

## Estrutura do Projeto

- `main.py` — Ponto de entrada (abre a GUI por padrão; `--cli` usa modo terminal) e proteção de instância única via socket Unix.
- `build-linux.sh` — Script para gerar o pacote `.deb` nativo.
- `requirements-linux.txt` — Dependências Python para ambiente Linux.
- `flow/webview_gui.py` — Ponte Python ↔ JS (`pywebview` / WebKitGTK), controle de janelas e integração com o loop GTK.
- `flow/ui/` — Interface HTML/CSS/JS no padrão Paroni System (`index.html`, `config.html`, `server_config.html`, `logs.html`, `i18n.js`).
- `flow/tray.py` — Ícone nativo na bandeja do Linux (`AyatanaAppIndicator3` / `Gtk.StatusIcon`).
- `flow/config.py` — Persistência em `~/.config/flow/config.json` e autostart via `~/.config/autostart/flow.desktop`.
- `flow/logger.py` — Logs thread-safe em memória e em `~/.config/flow/flow.log`.
- `flow/service.py` — Orquestrador de início, parada e reinício dos serviços Host/Cliente.
- `flow/input_kvm.py` — Captura global no Host (`evdev`), grade 3×6, worker assíncrono de hotkeys e protocolo `SINPUT`.
- `flow/input_injector.py` — Injetor de input no Cliente Linux (`XTest` no X11 + `UInput` dividido em 3 dispositivos virtuais).
- `flow/hotkeys.py` — Mapeamento de teclas, parser de combos e matcher de atalhos.
- `flow/audio_stream.py` — Captura e reprodução de áudio via PipeWire/PulseAudio (`parec` / `pacat` / `pactl`) no protocolo `SAUD`.
- `flow/clipboard_hub.py` — Hub-and-spoke multi-PC com filtro por cliente.
- `flow/clipboard_linux.py` — Leitura e escrita no clipboard Linux (X11 via `xclip` e Wayland via `wl-clipboard`).
- `flow/clipboard_crypto.py` — Criptografia ponta a ponta do clipboard (X25519 + HKDF-SHA256 + AES-256-GCM).
- `flow/protocol.py` — Protocolo binário TCP (`FLOW` v2) para textos, imagens e arquivos/pastas.
- `flow/discovery.py` — Descoberta automática de Hosts na rede local via UDP.
- `flow/updater.py` — Verificação de atualizações no GitHub Releases filtrada para pacotes `.deb`.
- `tests/test_flow.py` — Suíte de testes automatizados.

---

## Portas e Firewall (`ufw`)

No computador **Host**, libere as portas abaixo (a partir da **Porta base**, padrão `50505`):

| Serviço | Protocolo | Porta padrão |
| --- | --- | --- |
| Clipboard | TCP | `50505` |
| Descoberta | UDP | `50506` |
| Áudio | TCP | `50507` |
| Inputs (Mouse/Teclado) | TCP | `50508` |

Exemplo com `ufw`:

```bash
sudo ufw allow 50505/tcp
sudo ufw allow 50506/udp
sudo ufw allow 50507/tcp
sudo ufw allow 50508/tcp
```

> **Retorno rápido ao Host:** quando a trava de cursor está desativada, pressione `ScrollLock` ou `Pause` para voltar imediatamente ao Host.

---

## Testes

```bash
python3 -m unittest discover -s tests -v
```
