# Como ligar o TotalPass no MayaFit (manual do estúdio)

Com o TotalPass ligado, o aluno faz o check-in no app do TotalPass e o MayaFit:
- confirma o check-in na hora;
- cadastra sozinho o aluno que ainda não existe, com nome, CPF, e-mail e telefone vindos do TotalPass;
- marca a presença na aula dele de agora, se houver;
- registra a entrada em Controle de acesso.

Os check-ins do dia aparecem na **tela inicial**.

## O que você precisa
- A **chave da sua unidade** no TotalPass (`place_api_key`). Peça ao suporte de academias do TotalPass ou copie do painel do TotalPass.
- Acesso de **administrador (Full)** no MayaFit.

## Passo a passo
1. No MayaFit, abra **Configurações › Integrações › TotalPass**.
2. Se você tem mais de uma unidade, escolha a unidade.
3. Em **Chaves do TotalPass**:
   - **Chave do parceiro (partner):** já vem preenchida pela equipe MayaFit. Se estiver vazia, fale com o suporte.
   - **Chave da unidade (place):** cole aqui a `place_api_key` da sua academia.
   - **Ambiente:** escolha **Produção**.
4. Clique em **Salvar** e depois em **Testar conexão**. A mensagem deve ser "Conexão com o TotalPass OK".
5. Em **Check-in automático**, clique em **Ligar check-in automático**. Pronto.

## Dicas
- **Criar aluno automaticamente:** deixe ligado para que quem vem pelo TotalPass pela primeira vez já entre no cadastro.
- **Check-in com erro:** se um check-in aparecer em vermelho na tela inicial (por exemplo, "check-in expirou"), peça ao aluno para refazer o check-in no app.
- **Histórico:** o histórico completo de cada aviso fica em **Integrações › TotalPass › Últimos eventos**.
