# Projetos como camada de contexto e configuração

**Status:** brainstorm / proposta em elaboração  
**Data:** 2026-12-06  
**Escopo:** definição funcional e diretrizes arquiteturais preliminares. As recomendações deste documento não representam decisões de implementação aprovadas.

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

O sistema deverá resolver a configuração efetiva antes de executar cada interação, considerando os três níveis.

É desejável registrar informações suficientes para rastrear o que foi aplicado em cada execução, incluindo valores efetivos e sua origem (sistema, projeto ou conversa). Também deve ser possível identificar a revisão das instruções do Projeto utilizada.

Isso permitirá diagnosticar diferenças de comportamento e entender o efeito de alterações feitas posteriormente.

## 4. Configurações do Projeto

Campos inicialmente previstos:

| Campo | Finalidade |
| --- | --- |
| Nome | Identificar o Projeto na interface. |
| Descrição | Explicar brevemente o contexto ou objetivo do Projeto. |
| Modelo | Definir o modelo padrão das conversas do Projeto. |
| Reasoning | Definir o esforço de raciocínio padrão. |
| Velocidade | Definir uma preferência de velocidade de execução, caso exista parâmetro correspondente no runtime. |
| Developer Instructions | Adicionar instruções específicas ao contexto do Projeto. |

Os campos de configuração devem poder ficar sem valor explícito quando a intenção for herdar a configuração do nível superior.

### 4.1. Modelo

O Projeto poderá definir um modelo padrão diferente do modelo global. O valor definido no Projeto será utilizado pelas conversas vinculadas, exceto quando houver override explícito na conversa.

A interface não deverá oferecer modelos incompatíveis com o runtime ou indisponíveis para a instância. A forma de consultar e validar os modelos disponíveis precisa ser investigada.

### 4.2. Reasoning

O Projeto poderá definir o nível de esforço de raciocínio padrão. Os valores aceitos devem corresponder exatamente aos níveis suportados pela versão do Codex/runtime utilizada pelo Onmyōji.

A lista de valores não deve ser presumida: precisa ser validada tecnicamente.

### 4.3. Velocidade

A proposta inclui uma preferência de velocidade, mas o significado técnico ainda não está definido.

Antes de expor esse campo, será necessário identificar se o Codex/runtime oferece um parâmetro específico que corresponda a essa intenção, quais valores aceita e como ele interage com modelo e reasoning. Se não houver parâmetro real correspondente, o campo não deve ser simulado ou apresentado como se tivesse efeito.

### 4.4. Developer Instructions

O Projeto poderá manter instruções adicionais que contextualizam o trabalho realizado nas conversas vinculadas.

Essas instruções devem ser armazenadas como configuração do Projeto, separadamente dos arquivos permanentes de identidade e instruções do Shikigami.

As instruções do Projeto são uma contribuição adicional ao mecanismo de composição existente. Elas não substituem as instruções gerais, a identidade do Shikigami, as instruções específicas do Shikigami, as contribuições de MCP ou as instruções obrigatórias do canal.

## 5. Composição das instruções

O Instruction Composer existente deverá ser estendido para incorporar as instruções do Projeto e, se adotadas, as instruções particulares da conversa.

Elementos já considerados na composição:

- Instruções gerais do Onmyōji.
- Identidade do Shikigami.
- Instruções específicas do Shikigami.
- Instruções do Projeto.
- Contribuições dos MCPs ativos.
- Instruções e overlays específicos do canal.

A lista acima é uma organização conceitual, não uma confirmação da ordem atual implementada no código. A ordem definitiva deverá ser determinada após inspeção do Composer real e de seus contratos.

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

É necessário investigar os pontos de inicialização de cada caminho e confirmar que todos passam pela mesma resolução de configuração e composição de instruções. Não assumir que isso já ocorre sem validar o código.

## 6. Associação entre Projetos e conversas

Recomendação inicial:

- Uma conversa pertence a, no máximo, um Projeto.
- Uma conversa também pode não pertencer a Projeto algum.
- Uma nova conversa pode ser criada a partir de um Projeto.
- Uma conversa existente pode ser associada a um Projeto ou transferida para outro.
- A conversa mantém uma referência estável ao Projeto, independente de renomeações.

### 6.1. Conversas sem Projeto

Deve continuar sendo possível criar conversas sem Projeto. Nesse caso, aplicam-se as configurações globais e eventuais configurações particulares da conversa.

A seleção de Projeto não deve ser obrigatória.

### 6.2. Mudança de Projeto

Recomendação: permitir transferir uma conversa entre Projetos ou removê-la de um Projeto.

Ao mudar a associação, as propriedades herdadas passam a ser resolvidas a partir do novo Projeto (ou do Sistema, se a conversa ficar sem Projeto). Overrides explícitos da conversa devem ser preservados, salvo ação explícita do usuário para removê-los.

A interface deve deixar claro que a mudança pode alterar o modelo, reasoning, velocidade e instruções efetivamente utilizados nas próximas interações.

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

A política exata de exclusão e retenção ainda precisa ser definida.

## 9. Interface web

A interface deverá oferecer uma área própria para administrar Projetos.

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
- Modelo.
- Reasoning.
- Velocidade, caso validada.
- Developer Instructions.
- Situação do Projeto.

Campos herdados devem ser visualmente diferenciados de valores explicitamente definidos no Projeto.

### 9.3. Criação e seleção de conversas

Ao iniciar uma conversa, o usuário poderá selecionar um Projeto ou continuar sem Projeto.

Na interface da conversa, o Projeto associado deverá permanecer visível e acessível para alteração, respeitando as regras de transferência.

### 9.4. Exibição da configuração efetiva

É desejável que a interface permita consultar a origem dos valores efetivos: Sistema, Projeto ou Conversa.

Isso reduz ambiguidades quando um valor exibido não corresponde ao padrão global ou quando uma conversa possui overrides.

## 10. Diretrizes arquiteturais preliminares

Estas diretrizes são hipóteses para orientar a investigação técnica, não decisões de implementação:

- Projetos devem ser persistidos como dados operacionais da instância, não como arquivos permanentes de configuração ou identidade do Shikigami.
- A solução deve reutilizar o mecanismo de persistência operacional já adotado pelo Onmyōji, após sua identificação e validação.
- Cada Projeto deve possuir identificador estável, independente do nome.
- Conversas devem referenciar o Projeto por identificador, quando houver.
- Um componente central deve resolver a configuração efetiva combinando Sistema, Projeto e Conversa.
- O Instruction Composer existente deve continuar sendo o ponto central de composição.
- A resolução deve ser reutilizada por todos os canais e caminhos de execução.
- Alterações de configuração e instruções devem permitir rastrear qual revisão foi aplicada a cada execução.

Não definir ainda tabelas, documentos de armazenamento, endpoints, migrações, nomes de classes ou componentes de interface sem antes examinar a arquitetura existente.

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
| Overrides por conversa | Permitir sobrescritas individuais. |
| Instruções da conversa | Complementar, nunca substituir, instruções superiores. |
| Mudança de Projeto | Permitir; preservar overrides explícitos da conversa. |
| Conversa sem Projeto | Permitir. |
| Arquivamento | Retirar da seleção padrão de novas conversas, preservando histórico. |
| Exclusão | Não excluir conversas automaticamente. |
| Canais | Aplicar a resolução e composição em todos os canais. |
| Alterações globais | Afetar Projetos e conversas que continuem herdando o valor. |
| Rastreabilidade | Registrar valores efetivos e origem/revisão das configurações e instruções aplicadas. |

## 13. Questões técnicas a investigar

Antes de fechar a especificação técnica:

1. Como o Onmyōji carrega atualmente as configurações globais de modelo e reasoning?
2. Quais níveis de reasoning são efetivamente aceitos pela versão do Codex/runtime utilizada?
3. Existe parâmetro real de velocidade? Quais são seus valores e efeitos?
4. Como os modelos disponíveis são descobertos, validados e apresentados?
5. Onde e como o Instruction Composer é montado em cada caminho de execução?
6. CLI, App Server, Telegram e interface web compartilham a mesma inicialização ou possuem caminhos distintos?
7. Como conversas e metadados operacionais são persistidos atualmente?
8. Como identificar e registrar revisões de Projeto e configurações efetivas sem duplicar desnecessariamente dados?
9. Como alterações de Projeto devem se comportar em conversas ativas e em execuções já iniciadas?

As respostas devem ser baseadas na leitura do código e das instruções vigentes do repositório, não em suposições.

## 14. Etapas sugeridas

### Etapa 1 — Projetos e configuração herdada

- CRUD básico de Projetos.
- Campos de identificação e descrição.
- Configurações próprias com suporte a herança global.
- Developer Instructions adicionais.
- Associação de novas conversas a Projetos.
- Criação de conversas sem Projeto.

### Etapa 2 — Resolução por conversa

- Resolver configuração efetiva em Sistema, Projeto e Conversa.
- Implementar overrides individuais.
- Permitir transferir conversas entre Projetos.
- Definir e implementar o comportamento de alterações em Projetos existentes.
- Exibir origem dos valores e garantir rastreabilidade.

### Etapa 3 — Integração e consistência

- Integrar a resolução de configuração a todos os caminhos de execução.
- Integrar instruções ao Composer existente.
- Validar CLI, App Server, Telegram, web e demais canais aplicáveis.
- Criar testes para precedência, herança, overrides, mudanças de Projeto e composição de instruções.

A divisão e a ordem das etapas poderão mudar após a investigação técnica.

## 15. Histórico

| Data | Registro |
| --- | --- |
| 2026-12-06 | Ideia inicial: criar Projetos pela interface web, com modelo, reasoning, velocidade e Developer Instructions próprios. |
| 2026-12-06 | Expansão do conceito: Projeto como camada de contexto entre Sistema e Conversa, com herança, overrides, associação, ciclo de vida, integração ao Composer e funcionamento multicanal. |
| 2026-12-06 | Inclusão de recomendações preliminares, decisões a confirmar, questões técnicas e etapas sugeridas. |
