# Projetos como camada de contexto e configuração

**Status:** brainstorm / proposta em elaboração  
**Data:** 2026-12-06  
**Escopo:** definição funcional e diretrizes arquiteturais preliminares. As recomendações deste documento não representam decisões de implementação aprovadas.

A revisão descreve as seções do catálogo de conversas, a escolha do diretório de trabalho e os contratos de implementação da Web UI ao Gateway. [Plano de implementação](../docs/draft/projetos-e-workspaces-web.md)

## 1. Contexto

O Onmyōji possui configurações globais do sistema, identidades de Shikigamis, instruções específicas de cada Shikigami, contribuições de MCPs e instruções próprias dos canais. A proposta é introduzir **Projetos** como uma camada intermediária de organização e configuração para conjuntos de conversas.

A funcionalidade será administrada pela interface web. Um Projeto permitirá trabalhar em determinado contexto com configurações e instruções próprias, sem alterar a identidade permanente do Shikigami nem os padrões globais do sistema.

## 2. Objetivo e conceito

Permitir que um mesmo Shikigami atue em diferentes contextos de trabalho, mantendo um conjunto de conversas associado a cada contexto e aplicando configurações específicas.

Exemplos ilustrativos de projetos: Desenvolvimento, Pesquisa, Administração ou Uso pessoal.

O Projeto deve ser entendido como **contexto de trabalho**, não como uma nova identidade ou um novo agente.

### 2.1. Separação de responsabilidades

- **Onmyōji / Sistema:** infraestrutura, políticas e configurações globais.
- **Shikigami:** identidade e comportamento permanente do agente.
- **Projeto:** contexto, instruções e configurações compartilhadas por um conjunto de conversas.
- **Conversa:** interação específica, com eventuais configurações e instruções particulares.

Projetos não devem criar, duplicar ou modificar identidades de Shikigamis.

## 3. Hierarquia e resolução de configurações

A hierarquia proposta é:

1. **Sistema:** valores globais padrão.
2. **Projeto:** valores definidos para aquele contexto.
3. **Conversa:** valores particulares daquela conversa.

A precedência efetiva é **Conversa > Projeto > Sistema**.

Para cada propriedade, o nível mais específico que possuir um valor explícito prevalece. Se um nível não definir aquela propriedade, o valor será herdado do nível imediatamente superior.

### 3.1. Herança dinâmica

Recomendação: armazenar no Projeto apenas os valores que ele realmente define, deixando ausentes os campos que devem herdar o padrão global.

Não copiar os valores globais para o Projeto no momento de sua criação. Isso evita transformar uma herança em uma cópia desatualizada.

Consequências esperadas:

- Uma alteração global afeta os projetos que não definiram aquela propriedade.
- Uma alteração no Projeto afeta as conversas que não sobrescreveram aquela propriedade.
- Uma configuração explícita em nível de conversa prevalece sobre alterações nos níveis superiores.
- A interface deve distinguir valores definidos localmente de valores herdados.

Esse comportamento é uma recomendação a confirmar. É necessário decidir se determinadas configurações deverão ser congeladas por conversa ou se todas seguirão a herança dinâmica.

### 3.2. Configuração efetiva

Para conversas vinculadas, a proposta é resolver a configuração efetiva ao admitir cada mensagem ou meta, considerando os três níveis. O trabalho aceito mantém esse contexto durante a execução. Para conversas sem projeto, conservar a regra vigente de usar os padrões registrados na criação e os ajustes explícitos da conversa.

É desejável registrar informações suficientes para rastrear o que foi aplicado em cada execução, incluindo valores efetivos e sua origem (sistema, projeto ou conversa). Também deve ser possível identificar a revisão das instruções do Projeto utilizada.

Isso permitirá diagnosticar diferenças de comportamento e entender o efeito de alterações feitas posteriormente.

## 4. Configurações do Projeto

Campos inicialmente previstos:

| Campo | Finalidade |
| --- | --- |
| Nome | Identificar o Projeto na interface. |
| Descrição | Explicar brevemente o contexto ou objetivo do Projeto. |
| Diretório de trabalho | Escolher entre a pasta padrão da instância e uma pasta própria, usada como `cwd` das sessões e dos turnos do Codex. |
| Modelo | Definir o modelo padrão das conversas do Projeto. |
| Reasoning | Definir o esforço de raciocínio padrão. |
| Velocidade | Definir uma preferência de velocidade de execução, caso exista parâmetro correspondente no runtime. |
| Developer Instructions | Adicionar instruções específicas ao contexto do Projeto. |

Os campos de configuração devem poder ficar sem valor explícito quando a intenção for herdar a configuração do nível superior.

### 4.1. Modelo

O Projeto poderá definir um modelo padrão diferente do modelo global. O valor definido no Projeto será utilizado pelas conversas vinculadas, exceto quando houver override explícito na conversa.

A interface reutilizará o catálogo `model/list` que a Web UI já consulta pelo App Server. A lista de modelos disponíveis depende do executável configurado e da conta em uso.

### 4.2. Reasoning

O Projeto poderá definir o nível de esforço de raciocínio padrão. O formulário oferece os níveis anunciados para o modelo efetivo e indica quando passa a valer um padrão devido a uma mudança de modelo.

### 4.3. Velocidade

A Web UI já oferece as velocidades anunciadas pelo catálogo para cada modelo. O Projeto poderá herdar a velocidade da instância ou definir uma opção válida para o modelo efetivo. O Gateway usa o nível de serviço selecionado ao iniciar o turno.

### 4.4. Developer Instructions

O Projeto poderá manter instruções adicionais que contextualizam o trabalho realizado nas conversas vinculadas.

Essas instruções devem ser armazenadas como configuração do Projeto, separadamente dos arquivos permanentes de identidade e instruções do Shikigami.

As instruções do Projeto são uma contribuição adicional ao mecanismo de composição existente. Elas não substituem as instruções gerais, a identidade do Shikigami, as instruções específicas do Shikigami, as contribuições de MCP ou as instruções obrigatórias do canal.

### 4.5. Diretório de trabalho

Todo Projeto tem um diretório efetivo. A opção inicial **Usar pasta padrão da instância** herda o diretório configurado no Codex CLI. **Usar diretório próprio** exige indicar uma pasta existente no servidor e validá-la com as permissões do daemon. Quando a pasta própria se torna indisponível, a conversa continua acessível, e o envio informa como corrigir a pasta antes de executar novamente.

O diretório efetivo orienta a descoberta de `AGENTS.md`, skills e configurações locais compatíveis com o runtime. O `README.md` fica disponível para leitura pelo agente e pode ser referenciado pelas instruções do repositório. A pasta é uma escolha do Projeto, exibida na conversa para consulta. [Contrato de diretório efetivo](../docs/draft/projetos-e-workspaces-web.md#o-que-o-diretório-próprio-deve-entregar)

## 5. Composição das instruções

O Instruction Composer existente deverá ser estendido para incorporar as instruções do Projeto e, se adotadas, as instruções particulares da conversa.

Elementos já considerados na composição:

- Instruções gerais do Onmyōji.
- Identidade do Shikigami.
- Instruções específicas do Shikigami.
- Instruções do Projeto.
- Contribuições dos MCPs ativos.
- Instruções e overlays específicos do canal.

O Composer atual já lê as instruções gerais e a identidade, incorpora instruções particulares do Shikigami quando disponíveis e agrega contribuições MCP. A extensão inclui os blocos de Projeto e conversa e mantém os contratos dos canais. A validação deve cobrir também a atualização de instruções em threads já abertas.

### 5.1. Princípios

- As instruções do Projeto complementam as instruções existentes; não as substituem.
- As instruções da conversa, se implementadas, também complementam as instruções superiores.
- Nenhuma instrução de Projeto ou conversa pode remover ou enfraquecer políticas de segurança e contratos obrigatórios do sistema ou do canal.
- O Composer deve continuar sendo o mecanismo central de composição. Não criar um segundo mecanismo paralelo para Projetos.
- A inclusão de instruções deve ser consistente em todos os caminhos de execução.

### 5.2. Canais e caminhos de execução

A funcionalidade não deve ficar limitada à interface web. As configurações e instruções resolvidas precisam ser respeitadas por todos os caminhos que iniciam ou continuam conversas, incluindo, conforme aplicável:

- Interface web.
- Codex CLI.
- Codex App Server.
- Telegram.
- Outros canais e integrações existentes.

A Web UI e o Telegram compartilham o Gateway, com contratos de sessão distintos. O launcher interativo, o CLI direto e o ingresso de eventos também têm entradas próprias. O plano detalhado prevê uma resolução comum e um vínculo de Projeto explícito em cada canal que o oferecer.

## 6. Associação entre Projetos e conversas

Recomendação inicial:

- Uma conversa pertence a, no máximo, um Projeto.
- Uma conversa também pode não pertencer a Projeto algum.
- Uma nova conversa pode ser criada a partir de um Projeto.
- Uma conversa existente pode ser associada a um Projeto ou transferida para outro.
- A conversa mantém uma referência estável ao Projeto, independente de renomeações.

### 6.1. Conversas sem Projeto

Deve continuar sendo possível criar conversas sem Projeto. Nesse caso, aplicam-se a pasta de trabalho padrão da instância, os padrões de modelo, raciocínio e velocidade registrados na criação e eventuais configurações particulares da conversa.

A seleção de Projeto não deve ser obrigatória.

### 6.2. Mudança de Projeto

Recomendação: permitir transferir uma conversa entre Projetos ou removê-la de um Projeto.

Ao mudar a associação, as propriedades herdadas passam a ser resolvidas a partir do novo Projeto. Ao voltar para **Sem projeto**, recuperar os padrões registrados na criação. Overrides explícitos da conversa devem ser preservados, salvo ação explícita do usuário para removê-los.

A interface deve mostrar alterações no diretório, nas instruções e nos padrões herdados. A transferência precisa respeitar o contexto das mensagens e metas já aceitas e confirmar que o runtime consegue aplicar o novo diretório com o histórico existente.

### 6.3. Efeito de alterações no Projeto sobre conversas existentes

Há duas estratégias possíveis:

- **Herança dinâmica:** conversas vinculadas recebem alterações futuras do Projeto nas propriedades que não sobrescreveram.
- **Configuração congelada:** a conversa mantém a configuração efetiva que possuía quando foi criada ou vinculada.

Recomendação preliminar: adotar herança dinâmica para as propriedades não sobrescritas, mantendo overrides explícitos em nível de conversa. Mudanças em instruções do Projeto também passariam a valer nas próximas interações, e a revisão aplicada seria registrada para rastreabilidade.

Essa escolha precisa ser confirmada, pois altera o comportamento de conversas em andamento e o histórico de execução.

## 7. Overrides em nível de conversa

Recomendação: permitir que uma conversa sobrescreva individualmente as propriedades configuráveis do Projeto, pelo menos:

- Modelo.
- Reasoning.
- Velocidade, se validada tecnicamente.
- Instruções adicionais da conversa.

Cada propriedade deve ser independente: sobrescrever o modelo não deve impedir que reasoning e instruções continuem sendo herdados.

A interface deverá permitir identificar, para cada propriedade, se o valor vem do Sistema, do Projeto ou da própria conversa, e oferecer uma forma explícita de voltar à herança.

Ainda é necessário definir se todos os campos poderão ser sobrescritos ou se haverá restrições.

## 8. Ciclo de vida dos Projetos

Operações funcionais consideradas:

- Criar.
- Consultar.
- Editar.
- Renomear.
- Arquivar.
- Reativar.
- Excluir.

### 8.1. Arquivamento

Recomendação: um Projeto arquivado deixa de aparecer como opção padrão para novas conversas, mas continua acessível para consulta e preserva suas conversas e histórico.

Deve ser possível reativá-lo.

### 8.2. Exclusão

Recomendação: excluir um Projeto não deve excluir automaticamente as conversas associadas.

Antes da exclusão, a interface deverá explicar o que acontecerá com essas conversas e exigir uma decisão explícita, por exemplo, mantê-las sem Projeto ou reassociá-las.

A primeira versão pode exigir que o usuário resolva todos os vínculos antes de habilitar a exclusão. As conversas preservam o histórico e seus anexos após a desvinculação.

## 9. Interface web

A interface deverá oferecer acesso a **Projetos** junto de **Conversas** no menu principal e pelo botão **Gerenciar projetos** no catálogo. **Configurações → Codex CLI** mantém os padrões da instância.

### 9.1. Listagem

Informações úteis na listagem:

- Nome.
- Descrição.
- Quantidade de conversas.
- Modelo configurado ou indicação de herança.
- Situação (ativo ou arquivado).

### 9.2. Edição do Projeto

A tela de edição deverá permitir configurar:

- Nome e descrição.
- Diretório de trabalho, com opção de herdar a pasta da instância, validar uma pasta própria no servidor e consultar o diretório efetivo.
- Modelo.
- Reasoning.
- Velocidade, caso validada.
- Developer Instructions.
- Situação do Projeto.

Campos herdados devem ser visualmente diferenciados de valores explicitamente definidos no Projeto.

### 9.3. Criação e seleção de conversas

O catálogo terá seções recolhíveis por Projeto e uma seção **Sem projeto**, com fixadas no início de cada seção e ações para iniciar uma conversa no contexto escolhido. A busca global continua disponível e pode ser limitada a um Projeto. Projetos arquivados ficam acessíveis por filtro.

Ao iniciar uma conversa, o usuário poderá selecionar um Projeto ou continuar sem Projeto. Ao partir de uma seção, o compositor já seleciona o Projeto correspondente. O registro é criado pelo primeiro envio ou pela ativação de uma meta.

Na interface da conversa, o Projeto associado deverá permanecer visível e acessível para alteração, respeitando as regras de transferência.

### 9.4. Exibição da configuração efetiva

É desejável que a interface permita consultar a origem dos valores efetivos: Sistema, Projeto ou Conversa.

Isso reduz ambiguidades quando um valor exibido não corresponde ao padrão global ou quando uma conversa possui overrides.

## 10. Diretrizes arquiteturais preliminares

Estas diretrizes são hipóteses para orientar a investigação técnica, não decisões de implementação:

- Projetos devem ser persistidos como dados operacionais da instância, não como arquivos permanentes de configuração ou identidade do Shikigami.
- A solução deve reutilizar o SQLite operacional do Gateway, onde a Web UI já guarda conversas, preferências, revisões e vínculos de execução.
- Cada Projeto deve possuir identificador estável, independente do nome.
- Conversas devem referenciar o Projeto por identificador, quando houver.
- Um componente central deve resolver a configuração efetiva combinando Sistema, Projeto e Conversa.
- O Instruction Composer existente deve continuar sendo o ponto central de composição.
- A resolução deve ser reutilizada por todos os canais e caminhos de execução.
- Alterações de configuração e instruções devem permitir rastrear qual revisão foi aplicada a cada execução.

Os contratos preliminares de persistência, endpoints e migração estão no plano de implementação para revisão. [Persistência e contratos HTTP](../docs/draft/projetos-e-workspaces-web.md#3-persistência-e-contratos-http)

## 11. Fora do escopo inicial

Para manter a primeira versão concentrada, recomenda-se não incluir inicialmente:

- Compartilhamento de Projetos entre usuários.
- Membros, papéis e permissões específicas por Projeto.
- Controle de acesso granular.
- Novas identidades ou Shikigamis criados automaticamente por Projeto.
- Um mecanismo alternativo de instruções separado do Composer existente.

Esses temas poderão ser avaliados posteriormente, caso exista necessidade real.

## 12. Decisões recomendadas para confirmação

A tabela consolida as recomendações discutidas. Nenhum item deve ser considerado aprovado apenas por estar registrado aqui.

| Tema | Recomendação preliminar |
| --- | --- |
| Relação entre Projeto e Shikigami | Projeto é contexto de trabalho; não altera a identidade do Shikigami. |
| Hierarquia de configuração | Conversa > Projeto > Sistema. |
| Valores não definidos | Herdar dinamicamente do nível superior. |
| Conversas existentes | Receber alterações nas propriedades herdadas do Projeto. |
| Conversas sem Projeto | Manter o comportamento vigente de padrões de execução registrados na criação e usar a pasta padrão da instância. |
| Diretório de trabalho do Projeto | Herança da pasta da instância ou pasta própria validada pelo Gateway. Usar o diretório efetivo na abertura e na execução da sessão. |
| Overrides por conversa | Permitir sobrescritas individuais. |
| Instruções da conversa | Complementar, nunca substituir, instruções superiores. |
| Mudança de Projeto | Permitir; preservar overrides explícitos da conversa. |
| Arquivamento | Retirar da seleção padrão de novas conversas, preservando histórico. |
| Exclusão | Não excluir conversas automaticamente. |
| Canais | Aplicar a resolução e composição em todos os canais. |
| Alterações globais | Afetar Projetos e conversas que continuem herdando o valor. |
| Rastreabilidade | Registrar valores efetivos e origem/revisão das configurações e instruções aplicadas. |

## 13. Questões técnicas a investigar

Antes de liberar a execução com pasta própria, validar em Windows e Linux a retomada e a ramificação em outro `cwd`, a atualização de instruções, a descoberta de perfis locais e os limites de escrita. Confirmar também o comportamento de metas nativas e da recuperação de trabalhos após reinício. O plano detalhado define os casos de aceite e as dependências por fluxo.

## 14. Etapas sugeridas

1. Qualificar o App Server e o isolamento entre diretórios.
2. Implementar persistência, resolução de configuração e execução Web.
3. Entregar a navegação, a administração de Projetos e as seções do catálogo.
4. Habilitar transferências com histórico após a certificação do runtime e validar o contexto compartilhado nos demais canais.

[Sequência de implementação e critérios de aceite](../docs/draft/projetos-e-workspaces-web.md#5-sequência-de-implementação-e-critérios-de-aceite)

## 15. Histórico

| Data | Registro |
| --- | --- |
| 2026-12-06 | Ideia inicial: criar Projetos pela interface web, com modelo, reasoning, velocidade e Developer Instructions próprios. |
| 2026-12-06 | Expansão do conceito: Projeto como camada de contexto entre Sistema e Conversa, com herança, overrides, associação, ciclo de vida, integração ao Composer e funcionamento multicanal. |
| 2026-12-06 | Inclusão de recomendações preliminares, decisões a confirmar, questões técnicas e etapas sugeridas. |
| 2026-12-06 | Revisão da navegação, das seções por Projeto, do diretório de trabalho efetivo e dos impactos de execução. |
