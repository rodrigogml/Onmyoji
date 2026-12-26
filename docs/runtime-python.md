# Runtime Python do Shikigami

Cada instância usa uma única seleção Python, declarada em `configs/onmyoji-system.toml`.

| Modo | Execução |
| --- | --- |
| `isolated` | Cria e usa somente `venv/` na raiz da instância. |
| `global` | Usa e instala dependências no executável Python configurado. |

Daemon, MCP, OAuth, e-mail, BTG, Mini Apps e OCR resolvem o mesmo interpretador. O modo `global` nunca cria nem utiliza `venv/`.

> [!WARNING]
> Escolher `global` permite instalar e atualizar bibliotecas compartilhadas com o sistema operacional. Para cumprir essa escolha em Python protegido por PEP 668, o runtime define `PIP_BREAK_SYSTEM_PACKAGES=1` somente no processo de instalação do pip, equivalente a [`--break-system-packages`](https://pip.pypa.io/en/stable/cli/pip_install/#cmdoption-break-system-packages). O setup informa esse efeito antes da instalação; a permissão não é persistida no terminal nem na configuração do pip e não se aplica ao modo `isolated`. As permissões de escrita do sistema continuam necessárias. Prefira `isolated` para manter as dependências separadas das bibliotecas do sistema.

> [!IMPORTANT]
> Ambientes antigos em `configs/daemon/venv`, `configs/mcp/venv` e `configs/mcp/ocr/advanced` não são removidos automaticamente, mas não são mais selecionados pelo Onmyōji.

O instalador inicial solicita o modo e o Python. Depois da instalação, abra **Configurações → Geral → Python e bibliotecas** no painel Web.

## Manutenção pela WebUI

O painel usa o Python do lançador Web para administrar a instância. A página continua acessível com o daemon parado, sem o SDK MCP ou com o interpretador configurado ausente. A consulta inicial não instala pacotes.

1. Em **Ambiente**, confira o modo, a versão e o executável. **Alterar ambiente** procura instalações de Python 3.11 ou superior no servidor. O painel valida a instalação selecionada antes de salvar. Uma mudança de configuração em outra aba exige atualizar os dados.
2. No modo isolado, o Python-base deve oferecer `venv` e `ensurepip`. **Criar ambiente isolado** cria apenas o ambiente e o pip. A primeira preparação de componentes também pode criá-lo. A troca do Python-base preserva um ambiente existente e só afeta uma criação futura. Se o instalador do ambiente estiver ausente, use **Preparar pip** quando disponível.
3. Em **Instalar ou reparar**, confira o destino e confirme o grupo desejado. Em modo global, confirme também o impacto sobre programas que compartilham o Python. A WebUI usa a conta operacional sem solicitar credenciais administrativas. Em destinos sem permissão de escrita, prefira o modo isolado.
4. Acompanhe o andamento em qualquer aba ou volte à página mais tarde. O painel compartilha uma reserva com as telas de PDF, OCR e Excel. Durante a preparação, aguarde antes de alterar o interpretador, controlar o daemon ou atualizar o sistema.
5. Verifique as versões em **Bibliotecas** e execute o **Diagnóstico**. Depois da troca de ambiente ou da atualização de dependências, reinicie o daemon em **Serviços → Daemon** e reabra as sessões MCP que usavam o ambiente anterior.

| Preparação | Escopo |
| --- | --- |
| Todos os básicos | Daemon com Web Push, base MCP, PDF e OCR básico. |
| Notificações Web Push | Transporte, identificação VAPID e dependências criptográficas usadas pelo daemon. |
| Daemon | Bibliotecas do supervisor e dos serviços, inclusive notificações. |
| Base MCP | Host MCP, cofres, OAuth, e-mail e validação de dados. |
| PDF e OCR básico | Base MCP e versões de bibliotecas documentais exigidas pela instância. |
| Excel desktop | Bibliotecas de automação no Windows. O Office é instalado à parte. |
| OCR avançado | Base MCP, PaddleOCR e modelos. CPU e GPU NVIDIA são alternativas. A preparação substitui a variante anterior e a opção NVIDIA exige suporte a CUDA 12.6. |

Os instaladores usam os requisitos do projeto. A API aceita os identificadores das instalações encontradas pelo servidor e dos grupos acima. **Bibliotecas** mostra também outros pacotes instalados para consulta. O diagnóstico de programas nativos verifica os locais padrão. Confira os caminhos de cada perfil nas [telas de documentos](../webui/docs/ui-guide.md#pdf-ocr-e-excel).

## Instalação global sem permissão de escrita

Uma mensagem como `Permission denied: '/usr/local/lib/python3.13/dist-packages/tzdata'` indica que a conta atual não pode gravar no destino global. A liberação de PEP 668 não concede essa permissão.

No Linux, a instalação dos componentes do daemon e a preparação do MCP verificam os diretórios de bibliotecas e executáveis do Python selecionado. Quando precisam de privilégios administrativos, o setup solicita autorização para usar `sudo`. O comando de instalação é tentado primeiro sem interação, respeitando `NOPASSWD` e a autenticação já válida; somente uma exigência de senha do próprio `sudo` abre a autenticação no terminal. Apenas o pip é elevado, e a validação continua sob a conta operacional. Em uma instância com conta dedicada, a etapa administrativa parte da conta instaladora, sem conceder `sudo` à conta do Shikigami. Na CLI do daemon, a autorização explícita corresponde à opção `install-runtime --use-sudo`.

Após atualizar o Onmyōji, prepare **Daemon** ou **Base MCP** no painel conforme os componentes necessários. Em uma instância com conta dedicada e runtime global, uma instalação que exigir privilégios administrativos depende da conta instaladora. No modo isolado, a preparação continua sob a conta dedicada, que mantém a posse de `venv/`.

Se a conta instaladora não puder usar `sudo`, peça ao administrador para preparar as dependências no Python configurado ou selecione `isolated` em **Python e bibliotecas** e prepare os componentes nesse ambiente. Instaladores que não oferecem elevação apresentam a orientação operacional e preservam a escolha de runtime. A criação, associação e o teste de cofres em **K. KeePass** dispensam a preparação do SDK MCP.

> [!NOTE]
> Não use `pip install --user` para corrigir essa falha: o Shikigami executa as verificações com `-I`, que exclui os pacotes do usuário. As dependências precisam estar disponíveis no interpretador e no ambiente selecionados.

## Pacotes gerenciados pela distribuição Linux

O erro `uninstall-no-record-file`, como `Cannot uninstall cffi 1.17.1`, pode ocorrer quando o pip tenta atualizar uma biblioteca fornecida pelo Debian sem metadados de remoção compatíveis. Privilégios administrativos não resolvem essa incompatibilidade.

No modo global, o instalador recupera esse caso quando o pacote da distribuição está fora do destino do pip e o novo destino tem prioridade de importação, como `/usr/local/lib/...` antes de `/usr/lib/...`. Ele resolve a versão exigida pelo conjunto de dependências, instala somente o pacote bloqueador nesse destino e retoma a instalação normal. Os arquivos e metadados da distribuição são preservados; a recuperação não aplica `--ignore-installed` ao conjunto inteiro de bibliotecas.

Se os destinos se sobrepõem ou não houver precedência de importação, o setup interrompe a operação com orientação para usar `isolated` ou solicitar o preparo do Python ao administrador. Não remova manualmente os metadados do pacote do Debian para contornar a falha.
