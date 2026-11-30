ELK

Repositório de produtos em código desenvolvidos pelo setor de Eletrônica da equipe FormulaCEM, da UFSC Joinville.

Aqui ficam o firmware, os scripts, as configurações e a documentação dos módulos eletrônicos do carro (sensores, expansores, aquisição de dados, comunicação etc.). O objetivo é ter tudo versionado, com histórico, para que qualquer integrante consiga encontrar, reproduzir e evoluir o trabalho dos colegas.

Estrutura do repositório

Cada produto fica em uma pasta própria na raiz, com o nome do produto em MAIÚSCULAS e sem espaços nem acentos.

ELK/
├── README.md
├── EXPANDER/          <- projeto STM32 (Sensor Module / expansor)
│   ├── Core/
│   ├── Drivers/
│   ├── *.ioc
│   └── README.md      <- o que é, como compilar, pinagem, versão
├── NOME_DO_PROJETO/
│   └── ...

Regras da estrutura:

Uma pasta por produto. Não misture dois projetos na mesma pasta.
Cada pasta tem seu próprio README.md com descrição, microcontrolador, ferramentas e como compilar.
Não suba arquivos gerados pela compilação (Debug/, Release/, *.o, *.elf, *.map, *.list). Cada projeto deve ter um .gitignore para isso.
Não suba senhas, chaves ou dados pessoais.
Visão geral do fluxo de trabalho
Não
Sim
Sim
Não, rejeitado
Começar a trabalhar
Atualizar o repositóriogit pull
Criar ou editar arquivosna pasta do seu projeto
Testou e compilousem erros?
Ver o que mudougit status
Selecionar os arquivosgit add
Registrar a versãogit commit -m 'mensagem'
Enviar ao GitHubgit push
Push aceito?
Pronto! Aparece no GitHub
git pullresolver conflitos se houver

Resumo: puxar → editar → adicionar → commitar → enviar. Sempre faça o pull antes de começar, para não trabalhar em cima de uma versão antiga.

Antes de tudo (só na primeira vez)
Conta no GitHub e acesso à organização FormulaCEMcodigo. Peça a um owner para te convidar e aceite o convite.
Instale o Git: https://git-scm.com/downloads
Configure seu nome e e-mail (aparecem nos commits):
bash
git config --global user.name "Seu Nome"
git config --global user.email "seu-email@exemplo.com"
Clone o repositório numa pasta de sua escolha:
bash
git clone https://github.com/FormulaCEMcodigo/ELK.git
cd ELK

Evite clonar dentro da pasta de outro projeto (por exemplo dentro de um workspace do STM32CubeIDE), para o Git não se confundir.

Opção 1: dar commit fora do VS Code (terminal)

Funciona em qualquer terminal: Git Bash, PowerShell ou CMD. Dentro da pasta ELK:

bash
# 1. Atualize antes de começar
git pull

# 2. Copie ou edite os arquivos do seu projeto em ELK/NOME_DO_PROJETO/

# 3. Veja o que mudou
git status

# 4. Escolha o que entra no commit
git add NOME_DO_PROJETO              # só a pasta do seu projeto (recomendado)
# git add .                          # tudo que mudou (use com cuidado)

# 5. Registre a versão com uma mensagem clara
git commit -m "Adiciona leitura de temperatura no EXPANDER"

# 6. Envie para o GitHub
git push origin main
Adicionando um projeto novo que está em outro lugar

Exemplo: um projeto do STM32CubeIDE que está no seu workspace.

bash
# dentro da pasta ELK
mkdir NOME_DO_PROJETO
# copie os arquivos do projeto para dentro dela, SEM as pastas de build (Debug, Release)

Crie um .gitignore dentro da pasta do projeto:

Debug/
Release/
*.o
*.d
*.elf
*.map
*.list
*.su
*.cyclo

Depois siga os passos git add, git commit e git push acima.

Opção 2: dar commit pelo VS Code (interface gráfica)

O VS Code já traz suporte a Git. Opcionalmente, instale as extensões GitHub Pull Requests e GitLens para ver histórico e autoria direto no editor, mas o fluxo abaixo não depende delas.

Abrir a pasta ELKFile > Open Folder
Clicar nos 3 pontinhosdo painel Source Controle escolher Pull
Editar ou adicionar arquivos
Abrir Source Controlícone de ramificação ouCtrl+Shift+G
Clicar no + ao lado dosarquivosStage Changes
Escrever a mensagemna caixa de texto
Clicar em Commit
Clicar em Sync Changesou Push
Conferir no GitHub

Passo a passo:

Abra a pasta do repositório (File > Open Folder, escolha a pasta ELK).
Atualize: no painel Source Control, clique nos três pontinhos (...) e escolha Pull.
Edite ou adicione os arquivos do seu projeto. Eles aparecem na lista de alterações.
Stage: clique no + ao lado de cada arquivo (ou no + de Changes para todos). Evite fazer stage de arquivos de build.
Mensagem: escreva uma mensagem curta e clara na caixa acima da lista.
Commit: clique no botão Commit.
Envie: clique em Sync Changes (ou nos ... > Push).
Na primeira vez, o VS Code abre o navegador para você entrar na sua conta do GitHub. Autorize.

Dica: se o VS Code perguntar "There are no staged changes. Would you like to stage all?", clique em Always só se tiver certeza de que não há arquivos indesejados na lista.

Boas práticas de commit
Um commit = uma mudança com sentido. Evite "vários assuntos num commit só".
Mensagem no imperativo e objetiva:
Adiciona driver do sensor de temperatura
Corrige leitura do ADC no canal 3
Atualiza README do EXPANDER
Teste e compile antes de enviar. O main deve sempre compilar.
Sempre faça git pull antes de começar e antes de enviar.
Trabalhou em um projeto? Mexa só na pasta dele. Isso evita conflitos com os colegas.
Mudou a pinagem, o clock ou a configuração do CubeMX (.ioc)? Escreva isso na mensagem do commit e atualize o README do projeto.
Problemas comuns
Sintoma	O que fazer
rejected ... fetch first ou non-fast-forward	Alguém enviou antes. Rode git pull, resolva conflitos se houver, e depois git push.
Permission denied ou erro 403	Sua conta não tem permissão de escrita. Peça acesso a um owner da organização.
Author identity unknown	Faltou configurar nome e e-mail (veja a seção "Antes de tudo").
fatal: not a git repository	Você está fora da pasta ELK. Entre nela com cd.
Arquivo .lock impedindo o git (File exists)	Garanta que nenhum git está rodando e apague o arquivo .lock indicado na mensagem.
Subiram arquivos de build sem querer	Adicione-os ao .gitignore e rode git rm -r --cached Debug antes do próximo commit.
Contato

Dúvidas sobre acesso ou organização do repositório: procure a liderança do setor de Eletrônica da FormulaCEM, UFSC Joinville.
