# Plano de implementação do acesso ao KeePass

**Ferramentas › Cofre & 2FA** oferece desbloqueio, seleção de cofre, navegação por pastas e leitura de usuários, senhas e códigos TOTP. **Configurações › Geral › Cofres KeePass** administra os perfis, provedores, executáveis e senhas de acesso. A edição do conteúdo do KDBX faz parte das próximas etapas.

## Capacidades do KeePassXC

O planejamento das operações considera os subcomandos da versão **2.8.0** do KeePassXC. A configuração de cada cofre mantém a ação **Testar acesso**, que usa o executável e o provedor do perfil para verificar a abertura do KDBX. [Manual do CLI 2.8.0](https://github.com/keepassxreboot/keepassxc/blob/2.8.0/docs/man/keepassxc-cli.1.adoc)

| Operação | Capacidade e integração prevista |
| --- | --- |
| Abrir e navegar | O CLI abre o KDBX e lista grupos e entradas. Para o portal, o adaptador deve retornar somente os metadados necessários e identificar os registros por UUID, inclusive quando títulos se repetirem. |
| Consultar TOTP | `show --totp` retorna o código atual. A tela recebe código e expiração, calculados com o relógio do servidor e os parâmetros da entrada. Período, quantidade de dígitos e algoritmo variam por entrada. |
| Cadastrar e editar | O CLI já adiciona e edita campos comuns e oferece operações de grupos. A gravação da configuração TOTP usa o suporte protegido a `otp` do PyKeePass, pois as opções de `add` e `edit` do CLI 2.8.0 não oferecem esse cadastro. |

O comando privado do Gateway lê o KDBX com PyKeePass pelo ambiente Python configurado no painel. A abertura e as consultas são executadas diretamente, com o provedor de credenciais do perfil, sem um turno do agente. A árvore segue as raízes permitidas e usa UUIDs para distinguir pastas e entradas com títulos iguais. [Leitura do KDBX](../../onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/vault_browser.py) · [Comando do Gateway](../../onmyoji-daemon/src/onmyoji_daemon/gateway/keepass.py)

## Desbloqueio da ferramenta

O portal exige uma sessão administrativa válida e desbloqueios independentes para **Cofre & 2FA** e **Cofres KeePass**. Cadastre o par de senhas das telas em **Senhas de acesso às telas**. A troca exige desbloqueio real em **Cofres KeePass** e confirmação da senha real atual. A troca revoga todas as autorizações existentes. O painel guarda verificadores com sal em `configs/web-ui/keepass-unlock.json`, verifica as duas senhas com o mesmo algoritmo e custo e compartilha o limite de tentativas entre as telas. [Recuperação local](../../docs/setup.md#recuperar-o-acesso-ao-cofre--2fa) · [Armazenamento de senhas da OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)

A senha real e a de disfarce se aplicam exclusivamente às duas telas. As configurações de MCP no portal usam a sessão administrativa. Quando uma integração precisa abrir o KDBX, o backend autentica o acesso pelo provedor do perfil KeePass selecionado.

O catálogo de **Cofres KeePass** e suas operações exigem o desbloqueio real dessa tela. Com a senha de disfarce, a resposta contém apenas o painel vazio e o erro simulado de localização da ferramenta. As senhas das telas são digitadas em campos mascarados que ficam fora dos dados nativos do formulário. O JavaScript envia seus valores por POST e limpa os campos imediatamente. Os campos ficam disponíveis quando o navegador suporta a máscara. [Máscara de campos de texto](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/-webkit-text-security)

| Senha apresentada | Estado no navegador | Ação **Abrir cofre** |
| --- | --- | --- |
| Real | Exibe o seletor com os nomes dos perfis autorizados para a ferramenta. | O servidor valida o perfil e abre o KDBX. Se o acesso falhar, exibe a mensagem genérica. |
| De disfarce | Exibe o mesmo seletor, com os mesmos nomes, ordem, controles e foco. | Exibe sempre a mesma falha visível de uma abertura genuína e permanece no seletor. |
| Inválida | Mantém o formulário bloqueado e informa que não foi possível desbloquear. | A seleção permanece indisponível. |

A mensagem comum é **“Falha ao acessar o KeePass. Verifique a versão da ferramenta.”** A sessão de disfarce recebe uma autorização restrita ao seletor. O servidor encerra a tentativa antes de consultar o provedor, executar o CLI ou tocar no KDBX. Falhas de abertura genuínas e simuladas compartilham status HTTP, corpo da resposta, indicador de progresso e prazo mínimo de seis segundos.

## Sessão e proteção do conteúdo

- A autorização da ferramenta fica na sessão administrativa do servidor. Uma abertura confirmada associa o perfil à revisão do catálogo. Cada novo acesso deve validar a autorização e toda ação POST usa o CSRF do portal.
- Sair da seção protegida revoga sua autorização. Cada autorização também expira após o tempo de inatividade configurado, de um a trinta minutos com padrão de cinco, ou após trinta minutos no total. Alterar as senhas, sair do portal ou reiniciar o serviço revoga as duas. Se a revisão do catálogo mudar após a abertura, a ferramenta pede novo desbloqueio. As telas revalidam o acesso ao voltar pelo histórico e usam `Cache-Control: no-store`. [Sessões da OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
- O Gateway retorna o conteúdo por uma conexão de loopback autenticada por operação. O resultado trafega em memória e o KDBX é aberto somente durante a operação autorizada. As rotas de leitura aceitam POST e conferem a sessão, o CSRF, o perfil aberto e a revisão do catálogo.
- Ao abrir o cofre, o Gateway monta em uma leitura o índice de identificadores, títulos, caminhos e indicadores de disponibilidade dos campos. O navegador mantém esse índice em memória até trocar de cofre, sair ou bloquear. Navegação e busca usam o índice local. Fechar a busca restaura a pasta selecionada. Reabrir o cofre atualiza o índice a partir do KDBX. O Gateway rejeita índices acima de 8 MiB para evitar resultados parciais e limitar o uso de memória.
- O diálogo de detalhes inclui campos atuais, datas, etiquetas, nomes de anexos e campos personalizados. A cópia de usuário, senha e TOTP consulta o Gateway a cada ação. Campos personalizados protegidos também são consultados individualmente. Fechar o diálogo, sair da tela ou bloquear o cofre limpa valores revelados. Parâmetros de processo, URLs, logs, armazenamento do navegador e sessão PHP ficam livres de senhas mestras, sementes TOTP e valores revelados. A ação **Testar acesso** da configuração retorna o estado operacional do perfil.

## Etapas de implementação

1. **Bloqueio e seleção.** Entregue. Inclui cadastro das senhas, autorizações independentes, seletor de perfis e validação da abertura.
2. **Navegação e TOTP.** Entregue. Inclui índice de pastas e entradas em memória, busca por termos no título e no caminho, atalhos de cópia por entrada e diálogo de detalhes com campos protegidos mascarados. O código TOTP é exibido até sua expiração e pode ser solicitado novamente.
3. **Cadastros.** Adicione criação e edição de entradas e grupos, movimentação e exclusão confirmada. Aceite uma URI `otpauth://` ou uma chave de provisionamento para cadastrar e substituir o TOTP, com validação dos parâmetros e gravação protegida. Use revisão do banco e trava de escrita, valide a reabertura antes de publicar o KDBX criptografado e reaplique a autorização sobre a origem, o destino e os registros afetados. Trate conflitos com integrações e edições externas.
4. **Validação.** Use KDBX sintéticos para cobrir títulos duplicados, raízes restritas, KDBX inacessível, CLI incompatível, TOTP com parâmetros variados, concorrência e falha durante a gravação. Compare a experiência do disfarce com a de falha genuína no navegador e verifique no servidor que o disfarce nunca consulta credenciais, abre arquivos ou grava conteúdo. Exercite bloqueio, expiração, tentativa direta na API, recarga, histórico e duas sessões independentes.
