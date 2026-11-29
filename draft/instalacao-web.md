# Instalação do Shikigami via navegador

O bootstrap prepara uma instância utilizável pelo setup. O operador escolhe se quer configurá-la no console ou em um servidor local temporário. Console e navegador precisam produzir a mesma configuração operacional e permitir que o operador mude de canal sem repetir o clone. O assistente registra a configuração inicial do Codex. A instalação do daemon segue pelo menu de administração.

## Fases

| Fase | Entrega | Estado |
| --- | --- | --- |
| 1. Preparação | Validar os pré-requisitos, preservar o workspace escolhido e entregar a instância pendente aos dois canais. | Implementada |
| 2. Instalação inicial | Compartilhar a validação e a conclusão em Python e oferecer o wizard PHP e a escolha no bootstrap. | Implementada |
| 3. Primeira instalação sem passagem pelo console | Tratar instalação do Codex e autenticação por dispositivo, incluindo expiração, cancelamento e retomada. | Pendente |
| 4. Conta Linux dedicada | Separar o provisionamento administrativo e executar o configurador na conta operacional com as permissões já adotadas no console. | Pendente |
| 5. Paridade administrativa | Ampliar a Web UI com as operações do setup após concluir a instalação. | Pendente |

## Contratos da primeira entrega

- O bootstrap prepara a instância, os remotos e o workspace. A configuração inicial registra o caminho absoluto do workspace e a instalação pendente. Python e Git são pré-requisitos comuns. PHP CLI é exigido ao escolher o navegador.
- O lançador usa `127.0.0.1`, serve o wizard temporário e usa uma credencial nova por execução. Para reabrir, execute `python -B webui/start_setup.py` na instância criada. As escolhas ficam na sessão do navegador enquanto o servidor está ativo.
- O console e os formulários PHP usam operações Python comuns para validar e publicar a configuração. O backend valida o estado atual, os executáveis descobertos localmente e o catálogo disponível na conta do Codex.
- O wizard começa com a conta atual. A primeira entrega admite Codex instalado e autenticado, escolha do modo Python, modelo, esforço, sandbox e aprovação. Instalação do daemon e configuração das integrações ficam nas etapas administrativas.
- O PHP chama `setupInitial.py` com uma de três operações JSON, `inspect`, `catalog` ou `complete`. O console chama as rotinas Python em comum. A revisão recusa formulários vencidos e o bloqueio serializa a conclusão. A configuração do Codex preserva as seções fora do bloco gerenciado.

## Pendências para a retomada

- Tratar a instalação do Codex e o login por dispositivo como operações explícitas. O login deve usar o mesmo `CODEX_HOME` da instância e confirmar a conta antes da seleção de modelo. O [login por dispositivo do Telegram](../onmyoji-daemon/src/onmyoji_daemon/telegram_login.py) usa o mesmo protocolo e oferece uma referência.
- Separar a criação da conta Linux, ACLs e acesso Git do relançamento atual do setup. Preservar a política de acesso da conta instaladora e validar Python, Codex e os remotos na conta que executará o Shikigami.
- Planejar a administração posterior de daemon, Telegram, KeePass, MCPs e atualização em conjunto com o [plano de paridade da Web UI](../docs/draft/web-ui.md).
- Repetir a validação ponta a ponta no Linux e com uma conta real do Codex. A execução local no Windows usa um Codex simulado que responde ao protocolo do App Server e confirma o turno efêmero.
- Transformar consulta de catálogo e validação do modelo em tarefas com estado consultável e cancelamento pelo navegador. Na primeira entrega, a tela mostra que a requisição está em andamento e cada operação tem limite de tempo. Uma nova execução do servidor recomeça o formulário a partir da configuração persistida.
- Avaliar o atendimento pelo navegador para clones antigos cujo workspace ainda não foi registrado e catálogos de skills com scripts próprios sem estado inicial. Esses casos encaminham ao setup no console.

## Log

| Data | Trabalho | Próxima verificação |
| --- | --- | --- |
| 2026-11-29 | Confirmamos que o bootstrap já prepara Git e templates, mas perde o caminho do workspace personalizado no repasse ao setup. A Web UI existente é PHP. | Compartilhar a configuração de partida e a conclusão do wizard sem depender do daemon. |
| 2026-11-29 | Iniciamos a implementação do repasse, do lançador e do wizard. A instalação com conta atual é o primeiro recorte. | Exercitar bootstrap e console, testar o wizard no servidor local e registrar o que sobrar nesta lista. |
| 2026-11-29 | Bootstrap grava o workspace escolhido, oferece console ou navegador e retoma a instância existente. O novo template mantém os arquivos locais desse estado fora do Git. | Validar o caminho completo com o PHP e o setup em console. |
| 2026-11-29 | Wizard PHP e contrato Python concluídos. O teste HTTP no Windows prepara a configuração com workspace acentuado, preserva a seção MCP e reabre o setup em console. O teste também verifica autenticação, CSRF e isolamento da rota. | Repetir o fluxo em Linux e com autenticação real do Codex. |
| 2026-11-29 | Validação da versão 2026.11.29.4 com 162 testes focados e 25 subtestes aprovados. O teste de conta dedicada foi ignorado no Windows. A suíte de setup registrou duas falhas do EccoVox, também reproduzidas na versão anterior. | Validar o provisionamento e a finalização no Linux ao desenvolver a fase de conta dedicada. |
| 2026-11-29 | Exercitamos o bootstrap copiado com um upstream e um origin descartáveis. A instância manteve o workspace personalizado e pôde encerrar antes da configuração. A suíte completa teve 6.453 testes aprovados, 49 ignorados e 18 falhas, todas reproduzidas ao reexecutar os mesmos casos na versão anterior. | Retomar pelo login e pela instalação do Codex no navegador, com testes no Linux. |
