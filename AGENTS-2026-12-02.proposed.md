# Onmyōji

Esta é a base comum e versionada do Onmyōji. Ela fornece o daemon, os scripts de setup e os serviços MCP de integração para uma instância de Shikigami.

## Hierarquia da instância

Os arquivos da base — `onmyoji-daemon/`, `setupOnmyoji.py`, `docs/` e os recursos na raiz — pertencem ao projeto `Onmyoji`. Melhorias reutilizáveis da base devem ser desenvolvidas neste repositório e publicadas no seu remoto (`origin`). As fontes de skills específicas da instância ficam em `shikigami-skills/` e podem ser versionadas pelo repositório próprio do Shikigami.

`configs/`, `skills/`, `sessions/`, `state/`, `log/`, `tmp/` e diretórios equivalentes são locais e não versionados. Nunca coloque segredos, tokens, credenciais, bancos de conversas, logs ou staging em fontes versionáveis.

O workspace do agente é externo ao `CODEX_HOME`. Arquivos de trabalho, saídas, anexos temporários e dados de atividade devem permanecer no workspace configurado, nunca em `configs/` nem em `shikigami-skills/`.

## Artefatos temporários

`tmp/` é o único local temporário do repositório. Todo arquivo transitório, saída de compilação, cache ou banco de teste criado durante desenvolvimento, testes ou execução local deve ficar dentro dele; nunca crie diretórios temporários na raiz, em `configs/`, em `shikigami-skills/` ou em qualquer outra pasta do repositório. Testes devem usar `tmp_path` ou `TemporaryDirectory` já configurados para `tmp/`; não devem escolher o diretório temporário padrão do sistema nem criar caminhos próprios. Execute a suíte com `python -B -m pytest` para que o interpretador não grave bytecode fora de `tmp/`. Estado operacional persistente pertence a `configs/` ou ao workspace do Shikigami, conforme sua finalidade. `tmp/` é ignorado pelo Git e pode ser removido integralmente.

## GitHub

GitHub é exclusivamente o repositório remoto de versionamento. Não crie nem mantenha workflows, automações, verificações de qualidade ou qualquer dependência operacional em `.github/`; testes, validações e decisões de qualidade pertencem ao código e à execução local do projeto.

Após concluir e validar cada alteração, faça imediatamente o commit e o push para o remoto deste repositório (`origin`), sem aguardar nova solicitação do usuário. O commit deve conter somente os arquivos da alteração validada.

Antes de cada commit, incremente `SETUP_VERSION` em `onmyoji-daemon/src/onmyoji_daemon/state_layout.py`. A versão segue o formato `AAAA.MM.DD.N`: incremente `N` a cada commit na mesma data e reinicie-o em `0` quando `AAAA.MM.DD` mudar. Ao comunicar uma publicação ao usuário, informe a versão publicada; não informe o código do commit.

Arquivos `.proposed` fazem parte do fluxo versionado: não devem ser ignorados nem excluídos do commit enquanto aguardam avaliação. Ao criar ou atualizar uma proposta, faça o commit e o push do arquivo `.proposed` para o `origin`. A proposta só deve ser incorporada ao arquivo original após a aprovação do usuário. Depois da incorporação aprovada, exclua o arquivo `.proposed` e inclua no mesmo commit tanto a alteração do arquivo original quanto a exclusão da proposta; em seguida, faça o push desse commit.

## Implantação no Akuma

Após publicar cada alteração validada no `origin` do Onmyōji, atualize a instância em `C:/opt/Shikigami-Akuma`. Busque e integre `upstream/main` na branch atual do Akuma, preservando as alterações e os dados locais. Reinicie o serviço Windows `Akuma` e confirme pelo status do daemon que o processo está acessível e executa a versão publicada. Inclua a implantação e a verificação no resultado da entrega.

## Interface dos scripts de setup

Consulte `docs/setup-interface.md` antes de criar ou alterar uma interação dos scripts de setup. A moldura `screen()` é exclusiva de menus navegáveis com opção explícita de voltar. Assistentes, perguntas internas, diagnósticos, listagens e resultados usam apresentação em fluxo, sem uma nova moldura.

Escolhas enumeradas dentro de um roteiro devem usar identificadores numéricos e apresentar no prompt o número da alternativa que Enter adotará, como `Opção [2]:`. Entradas livres mostram o valor efetivo adotado por Enter; exceções semânticas devem deixar o efeito explícito, como `[vazio = todas]`. Confirmações binárias usam `S/n` ou `s/N`, com a alternativa padrão em maiúscula. `X` sempre cancela ou volta do contexto atual.

## Alteração de instruções e skills

Ao alterar arquivos `README.md`, `AGENTS.md`, `SKILL.md` ou qualquer arquivo `.md` de definição de skill (não se aplica a arquivos de scripts, wrappers e outros códigos):
	1. É estritamente proibido ao agente alterar diretamente o arquivo original, inclusive quando houver autorização explícita do usuário.
	2. O agente deve criar uma versão completa proposta no mesmo diretório do original, no formato `<nome-base>-AAAA-MM-DD.proposed.md`.
	3. A versão `.proposed` deve preservar todo o conteúdo inalterado do original e conter somente as alterações sugeridas. Ela é o único artefato que o agente pode criar ou revisar nesse fluxo.
	4. O usuário avalia o arquivo original e a versão `.proposed` e pode aceitar, rejeitar ou editar cada trecho proposto.
	5. Enquanto a proposta não estiver aprovada, o agente pode corrigir ou substituir somente o arquivo `.proposed`, seguindo o retorno do usuário.
	6. A incorporação de qualquer alteração ao arquivo original é feita exclusivamente pelo usuário, ou aplicadas pelo agente quando a mando do usuário. O usuário também pode descartar o arquivo `.proposed` quando desejar.
	7. Não considere conteúdo de arquivos `.proposed` criados por outros fluxos. O conteúdo vigente é sempre o do arquivo principal.
	8. Quando o usuário aprovar totalmente a proposta do arquivo `.proposed`, o arquivo `.proposed` deve ser eliminado.
	9. Se ao subir o código para o repositório existirem arquivos `.proposed` no repositório, ainda pendentes de aprovação ou descarte, avise o usuário para que pendências de edição não fiquem para trás.

