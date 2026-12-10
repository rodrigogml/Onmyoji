# NFS-e Nacional

O painel cadastra perfis de NFS-e, associa cada um a um certificado A1 no KeePass e testa o acesso ao Ambiente de Dados Nacional (ADN) de Contribuintes em **Produção**.

## Cadastrar um perfil

1. Confira em **Configurações › Geral › Cofres KeePass** se a conta que executa o painel consegue abrir o cofre pelo provedor do perfil.
2. Em **Configurações › MCP: Integrações › NFS-e Nacional**, inicie o cadastro na seção de perfis. Use o nome sugerido `default` para o primeiro perfil ou informe outro nome. Preencha o CNPJ do certificado e escolha o perfil KeePass na lista.
3. Confira o caminho da entrada KeePass, que inclui o nome do perfil. Para indicar outro destino, ative **Personalizar entrada KeePass** e informe o caminho completo da entrada, com os grupos separados por `/`.
4. Selecione o arquivo `.pfx` ou `.p12` de até 64 KiB. Informe a senha do arquivo, quando houver, e salve. A lista apresenta o titular, o CNPJ, a validade e o caminho KeePass associado.
5. Clique em **Testar comunicação** na linha do perfil. Uma resposta reconhecida do ADN informando ausência de documentos indica que a comunicação autenticada funcionou. Erros de transporte, certificado e autorização têm diagnósticos próprios.

Se uma aba aberta durante a atualização pedir para recarregar a página, use **Atualizar página** para carregar os controles do formulário.

O arquivo deve conter o certificado ICP-Brasil A1 e sua chave privada. Esta etapa usa o próprio CNPJ do certificado. O teste faz uma consulta por NSU para verificar a resposta do contribuinte em Produção. [Manual do ADN para contribuintes](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual/manual-contribuintes-api-adn-snnfse-v1-1-20261103.pdf) · [Endereços oficiais](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/apis-prod-restrita-e-producao/apis-prod-restrita-e-producao)

## Consultar e baixar documentos pelo MCP

- Use `nfse.listar_perfis` para localizar o perfil cadastrado no KeePass. As consultas aceitam `perfil` e `perfil_keepass`, ambos com valor inicial `default`.
- Chame `nfse.primeiro_nsu` com a data de disponibilização no ADN no formato `AAAA-MM-DD`. Se houver documentos naquela data, a ferramenta devolve `primeiro_nsu` e `apos_nsu`, o valor para incluir o primeiro documento na próxima consulta.
- Chame `nfse.baixar_lote` com `apos_nsu`. O ADN devolve documentos posteriores ao cursor, incluindo notas emitidas, recebidas e eventos disponíveis para o contribuinte. A ferramenta grava os XMLs no Work e retorna o caminho de cada arquivo e o `ultimo_nsu`. Para outro lote, passe esse valor em `apos_nsu`. O agente escolhe quantos lotes ler em cada consulta.
- Chame `nfse.gerar_danfse` com o caminho do XML de uma nota no Work. O BrazilFiscalReport gera o DANFSe localmente a partir do conteúdo desse XML e retorna o caminho do PDF, pronto para ser anexado. [Renderizador DANFSe](https://engenere.github.io/BrazilFiscalReport/pt/danfse/) · [Nota Técnica 008](https://www.gov.br/nfse/pt-br/noticias/danfse-novos-ajustes-de-leiaute-e-prorrogacao-do-prazo-para-adequacao)

O NSU segue a ordem de disponibilização. Para procurar por emissão ou competência, aplique o filtro aos XMLs recuperados.

## Armazenamento e acesso

O cadastro e o teste de comunicação usam a sessão administrativa do portal. O backend obtém a senha mestra do KDBX pelo provedor do perfil KeePass selecionado. O perfil KeePass precisa permitir o caminho escolhido em suas raízes de acesso. O caminho padrão é `<Shikigami>/MCP/NFSe:<perfil>:CertificadoA1`. O cadastro cria uma entrada nesse caminho ou no destino personalizado, grava `certificado.p12` como anexo e guarda a senha do PKCS#12 no campo protegido de senha. Se o destino já estiver ocupado, escolha outro caminho para preservar a entrada existente.

Para cadastrar, o KDBX precisa estar no mesmo volume do diretório `tmp/` da instância. A gravação prepara a cópia criptografada em `tmp/` e a publica por substituição atômica. Um cofre em outro volume retorna `vault_volume_mismatch` e é preservado.

O teste usa o arquivo e a senha que estão no cofre. A chave privada e a resposta fiscal permanecem no backend. O navegador recebe metadados do perfil e um diagnóstico resumido.

O formulário usa um campo mascarado para a senha do arquivo. O portal envia esse valor no cadastro e limpa o campo no início do envio.
