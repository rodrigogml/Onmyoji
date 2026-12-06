# Projetos com configurações e instruções próprias

**Status:** brainstorm  
**Data:** 2026-12-06  
**Escopo:** definição funcional inicial; nenhuma decisão de implementação foi aprovada.

## Contexto

O Onmyōji já possui configurações globais do sistema e um mecanismo centralizado para compor as Developer Instructions. A proposta é introduzir Projetos como uma camada de configuração que permita agrupar conversas com padrões próprios, sem alterar os padrões globais.

A funcionalidade será administrada pela interface web.

## Objetivo

Permitir criar e manter projetos. Cada projeto poderá definir configurações padrão que prevalecem sobre as configurações globais do sistema nas novas conversas vinculadas a ele.

As instruções específicas do projeto deverão ser incorporadas à composição de Developer Instructions já existente, e não substituir as instruções gerais, a identidade do Shikigami ou as contribuições dos MCPs.

## Configurações previstas no projeto

| Campo | Finalidade |
| --- | --- |
| Nome | Identificar o projeto na interface e na seleção de conversas. |
| Descrição | Registrar brevemente a finalidade do projeto. |
| Modelo | Definir o modelo padrão das conversas do projeto, sobrescrevendo o padrão global. |
| Reasoning | Definir o esforço de raciocínio padrão do projeto. |
| Velocidade | Definir a preferência de velocidade de execução do projeto. O significado técnico e os valores disponíveis ainda precisam ser especificados. |
| Developer Instructions | Instruções adicionais aplicáveis às conversas do projeto, compostas com as instruções já existentes. |

## Herança de configurações

A proposta inicial de precedência é:

1. Configuração explícita da conversa, quando houver.
2. Configuração definida pelo projeto.
3. Configuração global do sistema.

Quando o projeto não definir um valor para determinado campo, a conversa deverá herdar o valor global correspondente.

A seleção de um projeto ao criar uma conversa fará com que suas configurações sejam aplicadas àquela conversa. Alterações posteriores na configuração do projeto não devem modificar silenciosamente conversas já existentes; o comportamento de atualização ou migração dessas conversas precisa ser definido.

## Composição das Developer Instructions

O Composer existente deverá ser estendido para incluir as instruções do projeto, preservando a composição atual.

Elementos que já fazem parte da composição:

- Instruções gerais do Onmyōji.
- Identidade do Shikigami.
- Instruções particulares do Shikigami, quando presentes.
- Contribuições dos MCPs ativos.
- Instruções e overlays específicos do canal, quando aplicáveis.

As instruções do projeto serão uma contribuição adicional. Sua posição exata na ordem de composição deverá ser definida e documentada durante o desenho técnico. O conteúdo do projeto não deverá substituir nem enfraquecer os contratos de segurança e de canal.

## Interface web — escopo funcional inicial

- Listar projetos existentes.
- Criar um projeto.
- Consultar e editar a definição de um projeto.
- Definir modelo, reasoning, velocidade e Developer Instructions.
- Selecionar um projeto ao iniciar uma conversa.
- Permitir iniciar conversas sem projeto, mantendo o comportamento global atual.

A exclusão de projetos e o tratamento das conversas já vinculadas a eles precisam de definição específica.

## Comportamento das conversas

Cada conversa deverá manter uma referência ao projeto ao qual pertence, quando houver.

A configuração efetiva usada na execução deverá considerar a precedência de valores descrita acima. Também é desejável registrar a revisão da configuração do projeto e das instruções aplicada à conversa, permitindo diagnóstico e rastreabilidade.

A possibilidade de sobrescrever configurações individualmente em uma conversa foi considerada na discussão inicial, mas seu escopo e sua interface ainda precisam ser confirmados.

## Pontos em aberto

- O que exatamente significa **velocidade** no contexto do Codex: qual parâmetro ou recurso representa essa preferência e quais valores são válidos?
- Quais campos do projeto poderão herdar o padrão global por ausência de valor e quais terão valores obrigatórios?
- Uma conversa existente conservará permanentemente a configuração efetiva de sua criação ou poderá receber atualizações do projeto?
- Como uma conversa poderá sobrescrever uma configuração do projeto, caso essa possibilidade seja mantida?
- O que acontece com as conversas quando um projeto é renomeado, arquivado ou excluído?
- A seleção de projeto será obrigatória na criação de uma conversa ou haverá sempre a opção de conversa sem projeto?
- Como a interface apresentará a origem de cada configuração efetiva: sistema, projeto ou conversa?

## Fora do escopo deste brainstorm

Este documento não define ainda modelo de dados, endpoints, migrações, componentes de interface, estratégia de persistência ou alterações no runtime do Codex. Esses detalhes deverão ser tratados após a definição funcional.

## Histórico

| Data | Registro |
| --- | --- |
| 2026-12-06 | Ideia inicial: criar projetos pela interface web, com modelo, reasoning, velocidade e Developer Instructions próprios, prevalecendo sobre os padrões globais nas conversas do projeto. |
