# Instalação do Shikigami via navegador

O bootstrap prepara uma instância utilizável pelo setup. O operador escolhe se quer configurá-la no console ou em um servidor local temporário. Console e navegador precisam produzir a mesma configuração operacional e permitir que o operador mude de canal sem repetir o clone. O assistente registra a configuração inicial do Codex. A instalação do daemon segue pelo menu de administração.

## Fases

| Fase | Entrega | Estado |
| --- | --- | --- |
| 1. Preparação | Validar os pré-requisitos, preservar o workspace escolhido e entregar a instância pendente aos dois canais. | Implementada |
| 2. Instalação inicial | Compartilhar a validação e a conclusão em Python e oferecer o wizard PHP e a escolha no bootstrap. | Implementada |
| 3. Primeira instalação sem passagem pelo console | Instalar o pacote nativo do Codex e autenticar por dispositivo, com progresso, expiração, cancelamento e retomada. | Implementada |
| 4. Conta Linux dedicada | Separar o provisionamento administrativo e executar o configurador na conta operacional com as permissões já adotadas no console. | Pendente |
| 5. Paridade administrativa | Ampliar a Web UI com as operações do setup após concluir a instalação. | Pendente |

## Contratos da instalação inicial

- O bootstrap prepara a instância, os remotos e o workspace. A configuração inicial registra o caminho absoluto do workspace e a instalação pendente. Python e Git são pré-requisitos comuns. Ao escolher o navegador, o lançador verifica o PHP CLI e oferece instalá-lo quando precisar.
- O lançador usa `127.0.0.1`, serve o wizard temporário e usa uma credencial nova por execução. Para reabrir, execute `python -B webui/start_setup.py` na instância criada. As escolhas ficam na sessão do navegador enquanto o servidor está ativo.
- O console e os formulários PHP usam operações Python comuns para validar e publicar a configuração. O backend valida o estado atual, os executáveis descobertos localmente e o catálogo disponível na conta do Codex.
- O wizard configura a conta atual, prepara o Codex quando necessário e coleta o modo Python, modelo, esforço, sandbox e aprovação. Instalação do daemon e configuração das integrações ficam nas etapas administrativas.
- O PHP chama operações JSON de `setupInitial.py`. As operações de configuração validam a revisão recebida, serializam a conclusão e preservam as seções do Codex fora do bloco gerenciado. As operações do Codex têm estado privado em `tmp/` e o lançador mantém o processo ativo somente durante a sessão web.

## Preparação do PHP

A oferta aparece somente ao escolher o navegador ou reabrir o assistente web em uma instância sem PHP CLI compatível. O operador pode aceitar ou voltar à escolha do assistente. No Windows, o ZIP oficial é verificado pelo SHA-256 e publicado em `configs/web-runtime/php/`. No Linux, o gerenciador da distribuição usa os repositórios configurados. O lançador valida PHP 8.1 ou superior, sessões e `proc_open` antes de iniciar o servidor.

O Windows pode exigir a preparação do Microsoft Visual C++ Redistributable quando indisponível. No Linux, a disponibilidade de versões compatíveis e o acesso administrativo dependem da distribuição e dos repositórios locais. O fluxo continua oferecendo o setup em console quando esses requisitos não forem atendidos.

## Instalação e login do Codex

- A instalação consulta a distribuição oficial e usa a release oficial do GitHub quando o canal principal está indisponível. O Python confere o SHA-256 antes de extrair o pacote, valida o binário e mantém a versão em `configs/codex-cli/`. O wizard e o console reconhecem os executáveis desse diretório. A instalação mantém os pacotes fora do Git também nas instâncias criadas com templates anteriores.
- O login por dispositivo usa o App Server no `CODEX_HOME` da instância. O navegador mostra somente o endereço validado da OpenAI e o código temporário. O estado de sucesso depende de uma nova verificação pelo Codex CLI.
- A instalação e o login são tarefas separadas. O wizard permite cancelar e repetir a operação. A instância conserva o pacote validado e a autenticação confirmada quando o servidor é reaberto.

## Conta administrativa e acesso pela rede local

O assistente continua em `127.0.0.1`, protegido pela credencial temporária mostrada no terminal. Ele exige a criação da conta administrativa antes dos demais passos. Uma instância instalada pelo console pode reabrir o assistente local para criar sua conta. O assistente preserva uma conta já registrada.

O painel usa a conta persistente da instância e roda em loopback por padrão. O modo rede exige IP privado explícito e HTTPS com certificado e chave fornecidos pelo operador. O Python serve TLS e encaminha ao PHP local com uma credencial interna; o acesso ao serviço Windows continua restrito ao painel em loopback.

O arquivo `configs/web-ui/admin-auth.json` guarda hashes da senha e dos tokens de lembrança e fica fora do Git, inclusive em instâncias com templates antigos. O botão **Manter conectado neste dispositivo** cria uma lembrança independente de até 30 dias. **Sair deste dispositivo** revoga a lembrança atual e encerra sua sessão. Os cookies HTTPS são `Secure`, `HttpOnly` e `SameSite=Strict`. [Acesso ao painel](../docs/setup.md#painel-administrativo)

## Pendências para a retomada

- Validar o acesso em um celular real com certificado de rede confiável e repetir os testes do lançador em Linux. Avaliar troca e recuperação de senha e uma tela para revogar dispositivos autorizados à distância.
- Separar a criação da conta Linux, ACLs e acesso Git do relançamento atual do setup. Preservar a política de acesso da conta instaladora e validar Python, Codex e os remotos na conta que executará o Shikigami.
- Ampliar a administração posterior de daemon, Telegram, KeePass e MCPs. Validar o novo fluxo em Linux com systemd real. Processos fora de um serviço registrado seguem pelo setup de terminal, conforme o [plano de paridade da Web UI](../docs/draft/web-ui.md).
- Repetir a validação ponta a ponta no Linux e com uma conta real do Codex. Os testes HTTP no Windows usam um Codex simulado que confirma o desafio por dispositivo, responde ao catálogo e executa o turno efêmero.
- Transformar também a consulta de catálogo e a validação do modelo em tarefas com estado consultável e cancelamento pelo navegador. Essas duas ações ainda usam requisições com limite de tempo. Uma nova execução do servidor recomeça o formulário a partir da configuração persistida.
- Avaliar o atendimento pelo navegador para clones antigos cujo workspace ainda não foi registrado e catálogos de skills com scripts próprios sem estado inicial. Esses casos encaminham ao setup no console.

## Atualização Windows após a instalação

Pela Web UI, o assistente preserva as alterações locais antes de integrar o upstream. Quando a revisão integrada exige migração ou reinício, a etapa pendente fica registrada para confirmação. Se o controle do serviço Windows exigir elevação, o UAC autoriza somente o `sc.exe` no host. Git e migração continuam com o token da Web UI.

A recuperação fica disponível em **Atualização do sistema** após uma falha depois da parada. O navegador reaplica somente a etapa pendente quando consegue comprovar o estado do Git. Se a branch, a árvore de trabalho ou os arquivos não correspondem ao plano, a tela preserva o estado e indica que é preciso revisá-lo antes de retomar.

## Log

| Data | Trabalho | Próxima verificação |
| --- | --- | --- |
| 2026-11-29 | Confirmamos que o bootstrap já prepara Git e templates, mas perde o caminho do workspace personalizado no repasse ao setup. A Web UI existente é PHP. | Compartilhar a configuração de partida e a conclusão do wizard sem depender do daemon. |
| 2026-11-29 | Iniciamos a implementação do repasse, do lançador e do wizard. A instalação com conta atual é o primeiro recorte. | Exercitar bootstrap e console, testar o wizard no servidor local e registrar o que sobrar nesta lista. |
| 2026-11-29 | Bootstrap grava o workspace escolhido, oferece console ou navegador e retoma a instância existente. O novo template mantém os arquivos locais desse estado fora do Git. | Validar o caminho completo com o PHP e o setup em console. |
| 2026-11-29 | Wizard PHP e contrato Python concluídos. O teste HTTP no Windows prepara a configuração com workspace acentuado, preserva a seção MCP e reabre o setup em console. O teste também verifica autenticação, CSRF e isolamento da rota. | Repetir o fluxo em Linux e com autenticação real do Codex. |
| 2026-11-29 | Validação da versão 2026.11.29.4 com 162 testes focados e 25 subtestes aprovados. O teste de conta dedicada foi ignorado no Windows. A suíte de setup registrou duas falhas do EccoVox, também reproduzidas na versão anterior. | Validar o provisionamento e a finalização no Linux ao desenvolver a fase de conta dedicada. |
| 2026-11-29 | Exercitamos o bootstrap copiado com um upstream e um origin descartáveis. A instância manteve o workspace personalizado e pôde encerrar antes da configuração. A suíte completa teve 6.453 testes aprovados, 49 ignorados e 18 falhas, todas reproduzidas ao reexecutar os mesmos casos na versão anterior. | Retomar pelo login e pela instalação do Codex no navegador, com testes no Linux. |
| 2026-11-29 | Implementamos a instalação nativa e o login por dispositivo no wizard. Os trabalhos exibem progresso, aceitam cancelamento e liberam a seleção de modelo depois de confirmar o login da instância. | Exercitar a autorização com uma conta real em ambiente de validação. |
| 2026-11-29 | O teste HTTP com PHP real simulou uma instalação do zero, cancelou e retomou o login e concluiu o setup. No Windows, baixamos o pacote oficial do Codex CLI 0.172.0, validamos o SHA-256, executamos o binário e confirmamos que a instância o redescobriu. A suíte focada teve 295 testes e 25 subtestes aprovados, com um caso específico de Linux ignorado. | Validar a instalação nativa e a autorização por dispositivo no Linux. |
| 2026-11-29 | Implementamos a atualização local do Shikigami no Windows. O Git é verificado antes da parada, a migração roda depois do merge e o serviço só é retomado se estava ativo. O UAC autoriza somente o controle do serviço. | Validar o consentimento UAC em uma instância Windows de homologação com serviço registrado. |
| 2026-11-29 | Passaram 236 testes focados, incluindo oito cenários HTTP com PHP e Git reais e controle de serviço simulado. Foram exercitados cancelamento antes do merge, preservação de commits locais, falhas de migração e partida, retomada e reversão segura de um merge interrompido. A migração real foi repetida em uma instância temporária e a consulta nativa ao SCM foi exercitada no Windows. Uma verificação adicional cobriu o bloqueio de supervisor ativo no layout legado. | Ampliar o ciclo de atualização para Linux e processo local em fase posterior. |
| 2026-11-29 | O lançador passou a oferecer a instalação quando o usuário escolhe o navegador e o PHP falta ou é incompatível. Recusar a oferta mantém a instância e reabre a escolha do assistente. O README proposto documenta o fluxo e os requisitos. | Revisar a proposta do README. |
| 2026-11-29 | Passaram 73 testes focados e três subtestes, com um caso específico de Linux ignorado no Windows. Os testes cobriram consentimento, recusa, detecção de um executável antigo no PATH, reutilização do PHP privado, falhas de integridade e escolha de pacotes Linux com gerenciadores simulados. O smoke no Windows baixou o ZIP oficial do PHP 8.6.0 x64, conferiu o SHA-256 e executou a cópia privada. | Validar o fluxo de instalação em distribuições Linux reais. |
| 2026-11-29 | O assistente passou a exigir a conta administrativa. O painel ganhou login próprio, lembrança independente por navegador e acesso opcional por HTTPS na rede local. Instâncias configuradas pelo console podem criar a conta pelo assistente local. | Validar celular físico e Linux, e avaliar recuperação de senha e gerenciamento de dispositivos. |
| 2026-11-29 | Passaram 99 testes focados no Windows. Eles cobriram provisionamento obrigatório e concorrente, proteção CSRF, expiração, isolamento de transporte, revogação por dispositivo, atualização do serviço e uso do Git em instâncias novas e legadas. Foram repetidos 16 casos após verificar também a exclusão do arquivo de regras privado em clones legados. Em um IP privado do Windows, dois clientes HTTPS validaram um certificado de teste, recuperaram os logins e confirmaram que sair de um manteve o outro conectado. | Repetir a validação HTTPS a partir de outro dispositivo físico com um certificado confiável na rede. |
| 2026-12-01 | A tela de atualização passou a contar e revisar arquivos antes da consulta ao upstream. O painel indica o repositório e a branch do `origin`, publica a revisão confirmada no destino validado e permite reenviar o commit se o push falhar. Passaram 116 casos focados no Windows, incluindo destino alterado, bloqueio de `origin` que aponta para o upstream, retry com novos arquivos locais e regressões da atualização. O fluxo completo foi validado no Chromium com PHP, Git e repositórios descartáveis. | Exercitar o envio com as credenciais Git da instância de homologação. |
| 2026-12-02 | O assistente passou a mostrar requisições na etapa atual e o andamento da instalação ou do login no painel do Codex. Quatro testes HTTP e Chromium verificaram a espera pela autorização, a retomada da consulta, o envio único da etapa e a apresentação do resultado final. | — |
| 2026-12-02 | A atualização passou a reunir consulta e aplicação no mesmo card. A versão 2026.12.02.15 teve 88 casos distintos aprovados entre as rodadas, incluindo Chromium e HTTP com PHP, Git e processo de atualização reais. Os testes cobriram o push restrito ao `origin`, alterações novas antes do merge, mensagem de merge editável e retomada após adiar ou cancelar o reinício com serviço simulado. A migração com a versão final preservou o estado local. | Validar o consentimento UAC em um serviço Windows registrado e repetir a atualização em Linux com systemd real. |
