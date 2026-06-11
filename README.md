# Wispr PT-BR

Ditado local para Windows em português brasileiro.

- Segure `Ctrl+Win` para gravar.
- Fale normalmente.
- Solte `Ctrl+Win` para colar a transcrição na janela ativa.
- Roda localmente com `faster-whisper`.
- Histórico e dicionário ficam no seu computador.
- Tem modo de baixa latência por pausas: enquanto você ainda segura a hotkey, o app já transcreve pedaços quando detecta pausas naturais.

## Instalação rápida

No PowerShell:

```powershell
irm https://raw.githubusercontent.com/Kempao/wispr-ptbr/main/install.ps1 -OutFile "$env:TEMP\install-wispr-ptbr.ps1"
powershell -ExecutionPolicy Bypass -File "$env:TEMP\install-wispr-ptbr.ps1"
```

O instalador:

- baixa o `WisprPTBR.zip` da última release;
- extrai em `%USERPROFILE%\wispr-ptbr`;
- cria `config.json` e `corrections.json` se ainda não existirem;
- cria atalhos na Área de Trabalho e no Menu Iniciar;
- adiciona autostart no login;
- inicia o app.

## Como usar

- Abra qualquer campo de texto.
- Segure `Ctrl+Win`.
- Fale.
- Solte `Ctrl+Win`.
- O texto transcrito será colado automaticamente.

Se o app ativo estiver rodando como Administrador, rode o Wispr PT-BR como Administrador também; o Windows bloqueia paste/hotkey entre níveis diferentes de privilégio.

## Baixa latência por pausas

O Whisper local não é streaming real palavra por palavra no modelo usado aqui.

A otimização implementada é pause-aware com agrupamento de contexto:

- o microfone continua gravando enquanto você segura `Ctrl+Win`;
- quando o app detecta uma pausa natural, salva aquele trecho como segmento;
- segmentos curtos são agrupados antes de chamar o Whisper, para evitar interpretar uma palavra isolada sem contexto;
- cada grupo usa as últimas palavras já transcritas como contexto, sem repetir esse texto;
- quando você solta a hotkey, o app transcreve só o trecho final que ainda faltava;
- no fim, junta os grupos na ordem correta e cola uma única transcrição.

Isso reduz principalmente a espera em ditados médios/longos. Em frases muito curtas, o ganho é menor porque quase tudo ainda acontece depois de soltar.

Configurações relevantes em `config.json`:

```json
"pause_chunking_enabled": true,
"pause_chunk_silence_seconds": 1.0,
"pause_chunk_silence_rms": 0.008,
"pause_chunk_min_seconds": 3.0,
"pause_chunk_max_seconds": 22.0,
"pause_chunk_group_segments": 2,
"pause_chunk_group_min_seconds": 4.5,
"pause_chunk_context_words": 18
```

## Modelo padrão

O padrão é `base`, priorizando baixa latência.

Troque em `config.json` se quiser:

- `tiny`: mais rápido, menos qualidade.
- `base`: rápido, default atual.
- `small`: melhor PT-BR, mais lento.
- `medium`: mais qualidade, bem mais lento.
- `large-v3` / `turbo`: pesado; melhor com GPU ou CPU forte.

Depois de mudar o modelo, reinicie o app pela bandeja ou rode novamente.

## Dicionário e correções

Arquivo local:

```text
%USERPROFILE%\wispr-ptbr\corrections.json
```

Dois tipos de entrada:

- Vocabulário: força grafia preferida quando o termo aparecer.
- Correções: substitui interpretações erradas depois da transcrição.

Exemplo:

```json
{
  "version": 1,
  "vocabulary": ["Windows", "Ctrl+Win", "ChatGPT"],
  "replacements": [
    { "from": "Indos", "to": "Windows" }
  ]
}
```

Também dá para abrir pela bandeja:

- clique com botão direito no ícone do Wispr PT-BR;
- clique em `Dicionário`.

Correção rápida a partir do histórico:

- abra `Histórico` no painel;
- selecione a transcrição com erro;
- clique em `Criar fix`;
- edite a frase corrigindo só uma palavra/trecho, ou digite direto `errado > certo`;
- salve: o app adiciona a substituição no dicionário e atualiza aquela linha do histórico.

Exemplo direto:

```text
"lasarentinha" > "lazarentinha"
```

Também existe CLI:

```powershell
.\WisprPTBR.exe --fix-last '"lasarentinha" > "lazarentinha"'
```

## Painel, histórico e logs

Pela bandeja do Windows:

- `Abrir painel`: home, histórico, dicionário e configurações.
- `Histórico`: últimas transcrições.
- `Dicionário`: termos e substituições.
- `Config`: abre `config.json`.
- `Logs`: abre a pasta de logs.
- `Reiniciar Wispr`: reinicia o app.
- `Parar Wispr`: encerra o app.

Arquivos locais:

- `%USERPROFILE%\wispr-ptbr\config.json`
- `%USERPROFILE%\wispr-ptbr\corrections.json`
- `%USERPROFILE%\wispr-ptbr\history.sqlite3`
- `%USERPROFILE%\wispr-ptbr\logs\wispr.log`

Esses arquivos não são enviados para o GitHub.

## Instalação manual para desenvolvimento

Requisitos:

- Windows 10 ou 11.
- Python 3.11.
- Git.
- Microfone configurado no Windows.

Comandos:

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

## Build do executável

Com a venv ativa:

```powershell
python -m PyInstaller .\WisprPTBR.spec --noconfirm
.\dist\WisprPTBR\WisprPTBR.exe --self-test --load-model
```

Para gerar o ZIP de release:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\package_release.ps1 -Version dev
```

O ZIP sai em:

```text
release\WisprPTBR.zip
```

## Testes

```powershell
python -m pytest -q
```

## Troubleshooting

Se `Ctrl+Win` abrir Start/Search:

- reinicie o Wispr;
- se estiver ditando em app elevado, rode o Wispr como Administrador;
- confira nos logs se aparece `Hook nativo Ctrl+Win instalado`.

Se a transcrição estiver lenta:

- use `model: "base"` ou `model: "tiny"`;
- mantenha `beam_size: 1`;
- mantenha `pause_chunking_enabled: true`;
- feche apps pesados durante ditados longos.

Se a transcrição estiver ruim:

- confira o microfone padrão do Windows;
- use um microfone externo;
- abra `Dicionário` e adicione termos recorrentes;
- teste `model: "small"` se aceitar mais latência.

Se a primeira execução demorar:

- é normal: o modelo é baixado na primeira vez;
- depois fica no cache local do HuggingFace.

## Privacidade

- A transcrição roda localmente.
- Histórico, correções e logs ficam no PC.
- O release não inclui histórico, logs, gravações ou configuração pessoal.
