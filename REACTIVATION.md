# Reativação do atendimento receptivo — 01/12/2026

Ike autorizou validar e reativar a Maya nesta sessão. O baseline de produção foi recuperado em leitura do deployment Railway `02935179-8a12-4e78-ad13-36964a1bb3c6`; estava à frente da main. Primeiro commit reconcilia esse baseline e preserva assinatura Twilio, autenticação interna e gates de entrevista/disparo/chat legado.

`MAYA_INBOUND_ENABLED=true` habilita somente respostas ao webhook assinado, na conta e número da Maya. `MAYA_INBOUND_ALLOWED_RECIPIENTS` permite validar com remetente sintético antes de abrir a entrada. Vazio significa atendimento receptivo geral, nunca autorização de disparos proativos.

`MAYA_OUTBOUND_ENABLED=false`, `MAYA_WEB_CHAT_ENABLED=false` e `RECRUITMENT_WORKER_ENABLED=false` permanecem assim. Não há entrevista/configuração habilitada ou fila pendente. Nenhum candidato é inscrito, avaliado ou contatado retroativamente.

Histórico e anexos usam `maya_append_message`, RPC restrita a service_role que evita duplicatas e preserva mensagens concorrentes e controle humano. PESSOA pausa como assumida/Aguardando RH; PARAR encerra. Novas mensagens são registradas mesmo sob controle humano, sem resposta da IA. Operador autenticado só pode enviar texto para conversa assumida com entrada verificada nas últimas 24 horas. Templates e entrevistas mantêm o gate antigo.

O modelo recebe apenas histórico do remetente e vagas públicas abertas/ativas, sem ferramentas, dados de outros candidatos ou poder de alterar candidaturas. Anexos ficam para o RH; não são lidos automaticamente. Frêneze incluído. Falhas de IA retornam orientação de recrutamento.

Deploy pela main revisada. Rollback operacional: `MAYA_INBOUND_ENABLED=false` em Railway; não modificar os outros gates. Para reversão de código, usar o deployment anterior; a RPC aditiva pode permanecer.
