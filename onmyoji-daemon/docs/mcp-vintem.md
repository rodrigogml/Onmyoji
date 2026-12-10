# Vintém no MCP interno

O módulo `vintem.*` permite consultar e operar o Vintém pelo servidor MCP `stdio` do Onmyōji. Cada perfil representa uma instalação e uma credencial. O agente pode escolher entre perfis habilitados para contas diferentes sem trocar ou visualizar tokens.

## Cadastrar e ativar um perfil

1. Na instalação do Vintém, abra **Configurações do usuário → Tokens de integração** e emita um token para o Onmyōji. O Vintém exibe o valor completo uma vez.
2. No painel web do Onmyōji, abra **Configurações → MCP: Integrações → Vintém** e escolha **Adicionar perfil**. Informe o nome interno, o contexto, a origem HTTPS e o perfil KeePass. A entrada acompanha o nome interno no formato `APIs/Vintém/<nome interno>`. Marque **Personalizar entrada KeePass** para habilitar a edição do caminho. O token é lido e salvo no campo **Password** da entrada.
3. Selecione **Consulta** para permitir leituras e validação de instrumentos, ou **Consulta e operação** para também permitir alterações e importação de CSV.
4. Salve o perfil. O painel verifica a entrada e oferece a criação ou o preenchimento do campo se ele estiver vazio. Quando há um token salvo, use **Manter token atual** ou informe um novo valor e escolha **Substituir token**. **Gerenciar token**, na lista de perfis, reabre essa consulta a qualquer momento.
5. Use **Testar conexão** ou **Ativar perfil**. A ativação valida o token com uma consulta de categorias. Em perfis ativos, o painel testa um novo token antes da substituição. Com mais de um perfil ativo, cada chamada exige `profile`. Consulte os contextos com `vintem.list_profiles`.

O diagnóstico informa o status HTTP e a mensagem da origem, quando disponível. Se houver bloqueio da Cloudflare, o painel também mostra o código da borda e o identificador `CF-Ray` recebido. O cliente identifica o aplicativo com `User-Agent: Onmyoji-Vintem-MCP/1.0`. [Cloudflare Error 1010](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-1xxx-errors/error-1010/)

> [!IMPORTANT]
> O Vintém emite tokens com acesso de proprietário, válidos até a revogação. O modo **Consulta** é aplicado pelo Onmyōji. Para fazer a rotação, configure a nova credencial, teste o perfil e revogue o token anterior na interface do Vintém. A remoção do perfil web só retira seu cadastro no Onmyōji.

Se um perfil antigo usava um atributo personalizado, use **Gerenciar token** para salvar o valor no campo **Password** antes de ativar o perfil.

## Operações financeiras

| Namespace | Capacidades |
| --- | --- |
| `vintem.cadastros.*` | Contas, instituições, centros de custo, categorias e saldos |
| `vintem.lancamentos.*` | Grade, detalhes, vínculos, grupos, criação, edição, indicadores e exclusão |
| `vintem.compromissos.*` | Contas a pagar e a receber, séries, agendamento, baixa, vínculos e validação de Pix ou boleto |
| `vintem.conciliacao.*` | Pendências, candidatos, vínculos, conciliação de fatura, estorno e operações em lote |
| `vintem.extratos.*` | Contas de importação e upload de extratos ou faturas CSV |
| `vintem.transferencias.*` | Criação, classificação, desmembramento, conciliação e contrapartidas |
| `vintem.auditoria.*`, `vintem.fechamentos.*` | Auditoria, desauditoria, consulta e alteração de cortes |
| `vintem.relatorios.*` | Consultas, catálogos de filtros e relatórios salvos |

As escritas exigem `confirm=true`. As operações que divulgam `preview` devolvem o alvo e um `preview_id` sem enviar a escrita. Use esse identificador na confirmação com os mesmos argumentos e perfil. A prévia é local e as regras de negócio são verificadas pelo Vintém ao executar. Use os campos `anterior` e `versao` conforme a leitura do recurso. Em `outcome_unknown`, consulte o estado antes de repetir. Para baixas, vínculos e agendamento legado que aceitam `chave_operacao`, repita com a mesma chave e conteúdo.

Para importar, passe os caminhos absolutos dos arquivos em `arquivos` ao chamar `vintem.extratos.importar`. A ferramenta lê somente os arquivos indicados, aceita até 20 arquivos e 20 MiB por chamada e preserva no resultado as informações de processamento por arquivo. Para faturas XP em lote, informe `vencimentos` na ordem dos arquivos se precisar substituir as datas dos nomes.

O contrato financeiro abrange as 22 combinações de método e caminho autorizadas por Bearer. Emissão e revogação de tokens, senha e TOTP são administrados pela sessão do navegador. [Documentação da API Vintém](https://vintem.rodrigogml.eng.br/docs-api/) · [OpenAPI](https://vintem.rodrigogml.eng.br/docs-api/openapi.php)

## Atualizar o contrato

O arquivo `api_inputs.json` contém os schemas de entrada e o SHA-256 do OpenAPI usado na geração. O runtime usa esse contrato local. Para atualizar, salve o OpenAPI em `tmp/` e execute `python -B onmyoji-daemon/tools/build_vintem_inputs.py tmp/vintem-openapi.yaml` com PyYAML disponível. Revise os seletores e variantes em `catalog.py` e rode os testes de contrato, `stdio` e portal.
