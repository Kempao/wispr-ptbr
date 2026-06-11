# Wispr PT-BR

Ditado local para Windows em português brasileiro.

- Segure `Ctrl+Win` para gravar.
- Solte para transcrever.
- O texto é colado automaticamente na janela ativa.
- Roda localmente com `faster-whisper`.
- Mantém histórico e dicionário/correções no seu próprio computador.

## Requisitos

- Windows 10 ou 11.
- Git.
- Python 3.11.
- Microfone configurado no Windows.
- Internet na primeira execução para baixar o modelo escolhido.

Observação:

- O backend padrão é `faster-whisper`, então não precisa instalar `ffmpeg` para o uso normal.
- `ffmpeg` só é necessário se você trocar o backend para `openai-whisper`.

## Instalação rápida

No PowerShell:

```powershell
git clone https://github.com/Kempao/wispr-ptbr.git
cd wispr-ptbr
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .\config.example.json .\config.json
Copy-Item .\corrections.sample.json .\corrections.json
python .\wispr_hotkey.py --self-test --load-model
python .\wispr_hotkey.py
```

Se o PowerShell bloquear a ativação da venv:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
```

## Como usar

- Abra qualquer lugar onde dê para digitar texto.
- Segure `Ctrl+Win`.
- Fale.
- Solte `Ctrl+Win`.
- Aguarde o texto ser colado.

Durante a gravação, aparece uma pílula discreta acima da barra de tarefas com ondas do microfone.

## Rodar em background

Depois da instalação, para iniciar de novo:

```powershell
cd wispr-ptbr
.\.venv\Scripts\Activate.ps1
python .\wispr_hotkey.py
```

Para abrir o painel:

```powershell
python .\wispr_hotkey.py --app-gui
```

Para abrir o histórico:

```powershell
python .\wispr_hotkey.py --history-gui
```

Para abrir o dicionário/correções:

```powershell
python .\wispr_hotkey.py --corrections-gui
```

Para listar microfones:

```powershell
python .\wispr_hotkey.py --list-devices
```

Para testar dependências e carregar o modelo:

```powershell
python .\wispr_hotkey.py --self-test --load-model
```

## Escolher o modelo

Edite `config.json` e troque o valor de `model`.

Padrão recomendado:

```json
"model": "small"
```

Modelos aceitos pelo `faster-whisper` nesta versão:

- `tiny`: mais rápido, menor qualidade.
- `base`: rápido, qualidade básica.
- `small`: recomendação padrão para PT-BR em CPU; bom equilíbrio.
- `medium`: melhor qualidade que `small`, mas mais lento e pesado.
- `large-v1`: modelo grande antigo.
- `large-v2`: modelo grande v2.
- `large-v3`: qualidade alta, pesado; melhor com GPU ou CPU forte.
- `large`: alias para `large-v3`.
- `large-v3-turbo`: mais rápido que `large-v3`, ainda pesado.
- `turbo`: alias para `large-v3-turbo`.
- `distil-large-v2`: modelo destilado, mais rápido que large completo.
- `distil-large-v3`: modelo destilado baseado no large-v3.
- `distil-large-v3.5`: modelo destilado mais novo disponível no pacote.

Também existem modelos `.en`, como `tiny.en`, `base.en`, `small.en`, `medium.en`, mas eles são focados em inglês e não são recomendados para PT-BR.

Depois de trocar o modelo:

```powershell
python .\wispr_hotkey.py --self-test --load-model
python .\wispr_hotkey.py
```

## Ajustes úteis no config.json

Modelo:

```json
"model": "small"
```

CPU threads:

```json
"cpu_threads": 8
```

Idioma PT-BR:

```json
"language": "pt"
```

Forçar transcrição, não tradução:

```json
"task": "transcribe"
```

Hotkey:

```json
"hotkeys": ["ctrl+windows"]
```

Hook nativo para bloquear Start/Search durante o atalho:

```json
"hotkey_mode": "native_hook"
```

VAD para cortar silêncio:

```json
"vad_filter": true
```

Se a transcrição repetir palavras tipo `oi, oi, oi`, mantenha:

```json
"repetition_penalty": 1.12,
"no_repeat_ngram_size": 3,
"collapse_repeated_words": true
```

## Dicionário e correções

Arquivo:

```text
corrections.json
```

Exemplo de vocabulário:

```json
"vocabulary": [
  "Windows",
  "Ctrl+Win",
  "OpenAI",
  "Whisper",
  "ChatGPT",
  "AM Engenharia"
]
```

Exemplo de substituição:

```json
"replacements": [
  {
    "from": "Indos",
    "to": "Windows"
  }
]
```

As correções são usadas em duas etapas:

- Entram no prompt inicial do Whisper.
- São aplicadas depois da transcrição.

## Criar executável opcional

Se quiser gerar um `.exe` local:

```powershell
cd wispr-ptbr
.\.venv\Scripts\Activate.ps1
python -m PyInstaller WisprPTBR.spec --noconfirm
.\dist\WisprPTBR\WisprPTBR.exe --self-test --load-model
```

Depois, para criar atalhos para o `.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File .\create_shortcuts.ps1
```

## Onde ficam os dados

Por padrão, na pasta do projeto:

- `config.json`: configuração local.
- `corrections.json`: vocabulário e substituições.
- `history.sqlite3`: histórico local.
- `logs/wispr.log`: logs.
- `recordings/`: só é usado se `keep_recordings` estiver `true`.

Esses arquivos são ignorados pelo Git.

## Troubleshooting

Se `Ctrl+Win` abrir o menu Iniciar ou Windows Search:

- Reinicie o Wispr.
- Se estiver ditando em app aberto como Administrador, rode o Wispr como Administrador também.

Se a transcrição estiver ruim:

- Confira o microfone padrão do Windows.
- Teste com microfone externo.
- Rode `python .\wispr_hotkey.py --list-devices` e selecione o dispositivo correto em `input_device`.
- Tente `medium` se o PC aguentar.

Se a primeira execução demorar:

- É normal: o modelo é baixado na primeira vez.
- Depois disso, fica no cache local do HuggingFace.

## Privacidade

- O app transcreve localmente.
- Histórico e dicionário ficam no computador.
- Este repo não inclui seu histórico, logs, gravações nem `config.json` pessoal.
