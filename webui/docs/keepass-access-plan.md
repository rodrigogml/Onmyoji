# Plano de implementação do acesso ao KeePass

**Ferramentas › Acessar cofre** será a entrada do navegador para consultar e editar o conteúdo de cofres já cadastrados. **Configurações › Geral › Cofres KeePass** administra os perfis, os provedores e os executáveis. A entrega inicial registra o destino da ferramenta e apresenta o painel **Em preparação**.

## Capacidades do KeePassXC

A versão estável anunciada pelo projeto em 4 de dezembro de 2026 é a **2.8.0**. O diagnóstico da instância deve executar `--version` no comando configurado para o perfil e verificar as capacidades necessárias com a ajuda dos subcomandos. Ele precisa distinguir executável indisponível, operação incompatível e falha de abertura. O número da versão sozinho não determina se uma operação atende ao contrato do portal. [Distribuições oficiais](https://keepassxc.org/download/) · [Manual do CLI 2.8.0](https://github.com/keepassxreboot/keepassxc/blob/2.8.0/docs/man/keepassxc-cli.1.adoc)

| Operação | Capacidade e integração prevista |
| --- | --- |
| Abrir e navegar | O CLI abre o KDBX e lista grupos e entradas. Para o portal, o adaptador deve retornar somente os metadados necessários e identificar os registros por UUID, inclusive quando títulos se repetirem. |
| Consultar TOTP | `show --totp` retorna o código atual. A tela recebe código e expiração, calculados com o relógio do servidor e os parâmetros da entrada. Período, quantidade de dígitos e algoritmo variam por entrada. |
| Cadastrar e editar | O CLI já adiciona e edita campos comuns e oferece operações de grupos. A gravação da configuração TOTP usa o suporte protegido a `otp` do PyKeePass, pois as opções de `add` e `edit` do CLI 2.8.0 não oferecem esse cadastro. |

O resolvedor atual já testa o acesso, resolve um campo ou código TOTP e lê ou grava a URI TOTP protegida. A listagem atual de TOTP passa por uma exportação XML descriptografada. Para a ferramenta, implemente uma leitura direta que selecione metadados e aplique as raízes permitidas do perfil sobre a hierarquia real do KDBX. Aproveite os padrões de autenticação, bloqueio de gravação e publicação do projeto. Valide o PyKeePass no runtime isolado que atenderá a ferramenta. O módulo disponível no Python de uma conta pode ficar fora do ambiente usado pelo painel. [Resolvedor KeePass](../../onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/keepass.py) · [Gravação protegida](../../onmyoji-daemon/src/onmyoji_daemon/mcp/credentials/encrypted.py) · [Manual do CLI 2.8.0](https://github.com/keepassxreboot/keepassxc/blob/2.8.0/docs/man/keepassxc-cli.1.adoc)

## Desbloqueio da ferramenta

O portal exige uma sessão administrativa válida e um desbloqueio próprio de **Acessar cofre**. Na configuração, cadastre duas senhas distintas, uma real e outra de disfarce. Elas pertencem à ferramenta. O serviço usa o provedor do perfil para abrir o KDBX quando uma autorização real permite a operação. A alteração das senhas exige a senha real atual, com recuperação pelo setup local sob a conta operacional. Persista só os verificadores com sal e hash de senha, preferencialmente Argon2id. Na validação, verifique ambos com o mesmo algoritmo e custo e aplique a mesma política de tentativas. [Armazenamento de senhas da OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)

| Senha apresentada | Estado no navegador | Ação **Abrir cofre** |
| --- | --- | --- |
| Real | Exibe o seletor com os nomes dos perfis autorizados para a ferramenta. | O servidor valida o perfil e abre o KDBX. Se o acesso falhar, exibe a mensagem genérica. |
| De disfarce | Exibe o mesmo seletor, com os mesmos nomes, ordem, controles e foco. | Exibe sempre a mesma falha visível de uma abertura genuína e permanece no seletor. |
| Inválida | Mantém o formulário bloqueado e informa que não foi possível desbloquear. | A seleção permanece indisponível. |

A mensagem comum será **“Falha ao acessar o KeePass. Verifique a versão da ferramenta.”** A sessão de disfarce recebe uma autorização opaca com as mesmas características externas, limitada ao seletor. O servidor encerra a tentativa antes de consultar o provedor, executar o CLI ou tocar no KDBX. Use o mesmo status HTTP, corpo de resposta, indicador de progresso e retorno de foco para o erro de abertura real e simulado. Defina um prazo comum de resposta e teste a variação percebida em sucessos, falhas rápidas e tempos limite. O diagnóstico detalhado da versão fica em **Cofres KeePass**, condicionado ao desbloqueio real.

## Sessão e proteção do conteúdo

- Mantenha a autorização da ferramenta no servidor, associada à instância, à sessão administrativa, ao perfil selecionado e à revisão vigente. O navegador recebe apenas um identificador opaco. Valide a autorização em toda operação, inclusive buscas, revelações e gravações. Use o CSRF do portal nas ações POST.
- Os limites iniciais propostos são cinco minutos de inatividade e trinta minutos de duração máxima. **Bloquear**, sair do portal, mudar de perfil, alterar sua associação ou reiniciar o serviço invalida o acesso correspondente. O recurso **Manter conectado** vale para a sessão administrativa. A tela limpa códigos e campos revelados ao bloquear e revalida o acesso ao voltar pelo histórico. Use `Cache-Control: no-store` em respostas da ferramenta. [Sessões da OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
- Reserve um canal local autenticado para operações que retornam conteúdo. A ponte atual grava a saída do Python em um arquivo temporário e pode atender diagnósticos de estado. O conteúdo das entradas e os códigos trafegam em memória. Leia a senha mestra pelo provedor somente durante uma operação autorizada, libere o banco aberto ao terminar e filtre as respostas por campo.
- Na navegação, envie apenas identificadores, títulos, grupos e a indicação de TOTP. Revele senhas e códigos por ação explícita. Processos, parâmetros, URLs, logs, armazenamento do navegador e a sessão PHP devem ficar livres de senha mestra, semente TOTP e valores revelados. As ações de teste da configuração retornam estado operacional. Elas não concedem autorização para a ferramenta.

## Etapas de implementação

1. **Bloqueio e seleção.** Adicione o cadastro das duas senhas, a revogação de sessões e o diagnóstico do executável. Na ferramenta, use um único formulário de desbloqueio com os componentes do manual. Implemente a escolha do perfil e a falha comum antes de habilitar leitura de entradas.
2. **Navegação e TOTP.** Mostre grupos, caminho de navegação, busca por título dentro das raízes autorizadas e listagem no padrão de catálogo. Abra detalhes em painel próprio com ações explícitas para revelar e copiar. Para TOTP, mostre a validade calculada no servidor e só renove enquanto o código solicitado estiver visível e a sessão continuar válida.
3. **Cadastros.** Adicione criação e edição de entradas e grupos, movimentação e exclusão confirmada. Aceite uma URI `otpauth://` ou uma chave de provisionamento para cadastrar e substituir o TOTP, com validação dos parâmetros e gravação protegida. Use revisão do banco e trava de escrita, valide a reabertura antes de publicar o KDBX criptografado e reaplique a autorização sobre a origem, o destino e os registros afetados. Trate conflitos com integrações e edições externas.
4. **Validação.** Use KDBX sintéticos para cobrir títulos duplicados, raízes restritas, KDBX inacessível, CLI incompatível, TOTP com parâmetros variados, concorrência e falha durante a gravação. Compare a experiência do disfarce com a de falha genuína no navegador e verifique no servidor que o disfarce nunca consulta credenciais, abre arquivos ou grava conteúdo. Exercite bloqueio, expiração, tentativa direta na API, recarga, histórico e duas sessões independentes.
