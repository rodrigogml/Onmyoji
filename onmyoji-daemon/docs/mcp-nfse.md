# NFS-e Nacional

O painel cadastra o certificado A1 de uma empresa no KeePass e faz uma consulta autenticada ao Ambiente de Dados Nacional (ADN) de Contribuintes em **Produção Restrita**. Esta etapa prepara a credencial e verifica o acesso para uma futura sincronização de notas.

## Cadastrar um certificado

1. Em **Configurações › Geral › Cofres KeePass**, confira se o perfil do cofre pode ser aberto pela conta que executa o painel e seu processo de integração. Use as senhas de acesso do painel para desbloquear a administração de cofres.
2. Abra **Configurações › MCP: Integrações › NFS-e Nacional**. Selecione o perfil KeePass e informe um nome interno e o CNPJ do titular do certificado.
3. Selecione o arquivo `.pfx` ou `.p12` de até 64 KiB. Informe a senha do arquivo, quando houver, e salve. A lista apresenta o titular, o CNPJ e a validade.
4. Clique em **Testar comunicação** na linha do perfil. Uma resposta reconhecida do ADN informando ausência de documentos indica que a comunicação autenticada funcionou. Erros de transporte, certificado e autorização têm diagnósticos próprios.

O arquivo deve conter o certificado ICP-Brasil A1 e sua chave privada. Esta etapa usa o próprio CNPJ do certificado. O teste faz uma consulta por NSU para verificar a resposta do contribuinte em Produção Restrita. [Manual do ADN para contribuintes](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual/manual-contribuintes-api-adn-snnfse-v1-1-20261103.pdf) · [Endereços oficiais](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/apis-prod-restrita-e-producao/apis-prod-restrita-e-producao)

## Armazenamento e acesso

O cadastro grava `certificado.p12` como anexo da entrada `<Shikigami>/MCP/NFSe:<perfil>:CertificadoA1`. O campo protegido de senha recebe a senha do PKCS#12, distinta da senha mestra do KDBX. O perfil KeePass precisa permitir essa entrada em suas raízes de acesso. O painel exige uma sessão administrativa com desbloqueio real de cofres para o cadastro e o diagnóstico.

Para cadastrar, o KDBX precisa estar no mesmo volume do diretório `tmp/` da instância. A gravação prepara a cópia criptografada em `tmp/` e a publica por substituição atômica. Um cofre em outro volume retorna `vault_volume_mismatch` e é preservado.

O teste usa o arquivo e a senha que estão no cofre. A chave privada e a resposta fiscal permanecem no backend. O navegador recebe metadados do perfil e um diagnóstico resumido.
