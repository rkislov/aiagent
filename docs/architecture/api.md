# HTTP API · aiagent

[К документации](README.md)

Срез `fa23159`. Коды в последнем столбце объявлены в OpenAPI. В ходе обработки возможны дополнительные ответы.

| Метод | Путь | Обработчик | JSON | Параметры | Ответы |
|---|---|---|---|---|---|
| GET | `/` | [`create_app.index`](../../superagent/web/app.py#L2281) |  |  | 200 |
| POST | `/api/admin/confirm` | [`register_admin_confirmation.confirm`](../../superagent/web/admin_confirmation.py#L113) | AdminProof |  | 200, 422 |
| GET | `/api/admin/identity` | [`register_identity.settings`](../../superagent/web/identity.py#L18) |  |  | 200 |
| PUT | `/api/admin/identity/{kind}` | [`register_identity.save`](../../superagent/web/identity.py#L29) |  | kind | 200, 422 |
| POST | `/api/admin/identity/{kind}/test` | [`register_identity.check`](../../superagent/web/identity.py#L24) |  | kind | 200, 422 |
| GET | `/api/agent-templates` | [`register_agent_catalog.catalog`](../../superagent/web/agent_catalog.py#L126) |  |  | 200 |
| GET | `/api/agent-templates/accountant_1c` | [`create_app.accountant_template`](../../superagent/web/app.py#L1310) |  |  | 200 |
| GET | `/api/agent-templates/lawyer_rf` | [`create_app.lawyer_template`](../../superagent/web/app.py#L1305) |  |  | 200 |
| GET | `/api/agent-templates/security_auditor` | [`create_app.security_auditor_template`](../../superagent/web/app.py#L1295) |  |  | 200 |
| GET | `/api/agent-templates/software_developer` | [`create_app.developer_template`](../../superagent/web/app.py#L1300) |  |  | 200 |
| GET | `/api/agent-templates/work_manager` | [`create_app.work_manager_template`](../../superagent/web/app.py#L1289) |  |  | 200 |
| POST | `/api/agent-templates/{template_id}/install` | [`register_agent_catalog.install`](../../superagent/web/agent_catalog.py#L136) | InstallTemplate | template_id | 201, 422 |
| PUT | `/api/agents/{name}` | [`create_app.save_agent`](../../superagent/web/app.py#L1354) | Agent | name, markdown, create_only, expected | 200, 422 |
| POST | `/api/agents/{name}/build` | [`create_app.build_agent`](../../superagent/web/app.py#L1364) |  | name | 200, 422 |
| POST | `/api/agents/{name}/trial` | [`register_agent_catalog.trial`](../../superagent/web/agent_catalog.py#L152) |  | name | 200, 422 |
| GET | `/api/agents/{name}/versions` | [`register_agent_catalog.agent_versions`](../../superagent/web/agent_catalog.py#L88) |  | name, number, before | 200, 422 |
| GET | `/api/audit` | [`create_app.audit`](../../superagent/web/app.py#L1408) |  | agent, skill, status, date, limit, offset | 200, 422 |
| GET | `/api/audit/overview` | [`create_app.audit_overview`](../../superagent/web/app.py#L1437) |  | scope, account, agent, skill, status, date, limit, offset | 200, 422 |
| GET | `/api/audit/request` | [`create_app.audit_request`](../../superagent/web/app.py#L1453) |  | account, event_id, guest | 200, 422 |
| POST | `/api/auth/keycloak/finish` | [`register_identity.finish`](../../superagent/web/identity.py#L50) |  |  | 200, 422 |
| POST | `/api/auth/keycloak/start` | [`register_identity.start`](../../superagent/web/identity.py#L34) |  |  | 200 |
| POST | `/api/auth/login` | [`create_app.login`](../../superagent/web/app.py#L553) |  |  | 200, 422 |
| POST | `/api/auth/logout` | [`create_app.logout`](../../superagent/web/app.py#L581) |  |  | 200 |
| POST | `/api/auth/password` | [`create_app.change_password`](../../superagent/web/app.py#L593) |  |  | 200, 422 |
| POST | `/api/auth/recovery` | [`create_app.recovery`](../../superagent/web/app.py#L587) |  |  | 200, 422 |
| POST | `/api/auth/setup` | [`create_app.setup`](../../superagent/web/app.py#L549) |  |  | 200, 422 |
| GET | `/api/auth/state` | [`create_app.auth_state`](../../superagent/web/app.py#L534) |  |  | 200 |
| POST | `/api/auth/verify` | [`create_app.verify`](../../superagent/web/app.py#L557) |  |  | 200, 422 |
| GET | `/api/budgets` | [`register_budgets.get_limits`](../../superagent/web/budgets.py#L50) |  | project_id | 200, 422 |
| PUT | `/api/budgets` | [`register_budgets.set_limits`](../../superagent/web/budgets.py#L54) | Limits |  | 200, 422 |
| GET | `/api/channels/status` | [`create_app.channel_status`](../../superagent/web/app.py#L667) |  |  | 200 |
| POST | `/api/channels/{name}/test` | [`create_app.channel_test`](../../superagent/web/app.py#L1044) |  | name | 200, 422 |
| POST | `/api/chat` | [`create_app.chat`](../../superagent/web/app.py#L1803) | ChatRequest |  | 200, 422 |
| GET | `/api/chat/continuations` | [`create_app.continuations`](../../superagent/web/app.py#L1684) |  |  | 200 |
| POST | `/api/chat/drafts/claim` | [`register_chat_drafts.claim`](../../superagent/web/chat_drafts.py#L199) | Claim |  | 200, 422 |
| GET | `/api/chat/guides/{name}` | [`register_agent_catalog.preview_chat_guide`](../../superagent/web/agent_catalog.py#L107) |  | name | 200, 422 |
| GET | `/api/chat/runs/{run_id}` | [`create_app.browser_poll_chat`](../../superagent/web/app.py#L1736) |  | run_id, after, wait_ms | 200, 422 |
| POST | `/api/chat/runs/{run_id}/cancel` | [`create_app.cancel_poll_chat`](../../superagent/web/app.py#L1783) |  | run_id | 200, 422 |
| POST | `/api/chat/runs/{run_id}/clarify` | [`create_app.clarify_chat`](../../superagent/web/app.py#L1765) | Clarification | run_id | 200, 422 |
| POST | `/api/chat/runs/{run_id}/helpers/{name}/cancel` | [`create_app.cancel_helper`](../../superagent/web/app.py#L1775) |  | run_id, name | 200, 422 |
| POST | `/api/chat/runs/{run_id}/seen` | [`create_app.mark_seen`](../../superagent/web/app.py#L1701) |  | run_id | 200, 422 |
| POST | `/api/cloud-services/google/complete` | [`register_google_cloud.complete_google`](../../superagent/web/google_cloud.py#L64) | OAuthReturn |  | 200, 422 |
| POST | `/api/cloud-services/google/{source}/authorize` | [`register_google_cloud.google_authorize`](../../superagent/web/google_cloud.py#L39) |  | source | 200, 422 |
| GET | `/api/confirmations` | [`create_app.open_confirmations`](../../superagent/web/app.py#L1604) |  |  | 200 |
| POST | `/api/confirmations/{approval_id}` | [`create_app.decide`](../../superagent/web/app.py#L1642) | Decision | approval_id | 200, 422 |
| POST | `/api/confirmations/{approval_id}/garant` | [`create_app.receive_garant`](../../superagent/web/app.py#L1646) | BrowserResult | approval_id | 200, 422 |
| GET | `/api/connection-examples` | [`create_app.connection_examples`](../../superagent/web/app.py#L1268) |  |  | 200 |
| GET | `/api/connections/garant/browser-login` | [`create_app.garant_browser_login`](../../superagent/web/app.py#L1661) |  |  | 200 |
| GET | `/api/connections/settings` | [`create_app.source_settings`](../../superagent/web/app.py#L1080) |  |  | 200 |
| PUT | `/api/connections/settings` | [`create_app.save_source_settings`](../../superagent/web/app.py#L1086) |  |  | 200, 422 |
| PUT | `/api/connections/settings/{name}` | [`create_app.save_single_source`](../../superagent/web/app.py#L1095) |  | name | 200, 422 |
| POST | `/api/connections/settings/{name}/check` | [`create_app.check_single_source`](../../superagent/web/app.py#L1122) |  | name | 200, 422 |
| POST | `/api/connections/settings/{name}/folders` | [`create_app.imap_folders`](../../superagent/web/app.py#L1111) |  | name | 200, 422 |
| POST | `/api/connections/setup/{name}` | [`create_app.setup_pim_source`](../../superagent/web/app.py#L1160) |  | name | 200, 422 |
| POST | `/api/connections/setup/{name}/discover` | [`create_app.discover_pim_server`](../../superagent/web/app.py#L1148) |  | name | 200, 422 |
| POST | `/api/connections/{name}/test` | [`create_app.connection_test`](../../superagent/web/app.py#L1275) |  | name | 200, 422 |
| GET | `/api/conversations` | [`create_app.conversations`](../../superagent/web/app.py#L1464) |  | archived | 200, 422 |
| POST | `/api/conversations/import` | [`create_app.import_conversation`](../../superagent/web/app.py#L1479) | ImportConversation |  | 200, 422 |
| GET | `/api/conversations/{child}/compare` | [`register_branches.compare`](../../superagent/web/branches.py#L246) |  | child | 200, 422 |
| GET | `/api/conversations/{session_id}` | [`create_app.conversation_history`](../../superagent/web/app.py#L1518) |  | session_id | 200, 422 |
| GET | `/api/conversations/{session_id}/artifacts` | [`register_chat_artifacts.artifacts`](../../superagent/web/chat_artifacts.py#L104) |  | session_id | 200, 422 |
| POST | `/api/conversations/{session_id}/artifacts` | [`register_chat_artifacts.create_artifact`](../../superagent/web/chat_artifacts.py#L112) | Create | session_id | 201, 422 |
| DELETE | `/api/conversations/{session_id}/artifacts/{key}` | [`register_chat_artifacts.delete_artifact`](../../superagent/web/chat_artifacts.py#L144) |  | session_id, key, base_version | 204, 422 |
| GET | `/api/conversations/{session_id}/artifacts/{key}` | [`register_chat_artifacts.artifact`](../../superagent/web/chat_artifacts.py#L128) |  | session_id, key, version | 200, 422 |
| PUT | `/api/conversations/{session_id}/artifacts/{key}` | [`register_chat_artifacts.revise_artifact`](../../superagent/web/chat_artifacts.py#L133) | Edit | session_id, key | 200, 422 |
| DELETE | `/api/conversations/{session_id}/context` | [`register_dialog_history.detach_history`](../../superagent/web/dialog_history.py#L144) |  | session_id | 204, 422 |
| PUT | `/api/conversations/{session_id}/messages/{message_id}/feedback` | [`create_app.conversation_feedback`](../../superagent/web/app.py#L1527) | Feedback | session_id, message_id | 200, 422 |
| GET | `/api/conversations/{session_id}/messages/{message_id}/pdf` | [`create_app.conversation_pdf`](../../superagent/web/app.py#L1555) |  | session_id, message_id | 200, 422 |
| GET | `/api/conversations/{session_id}/messages/{message_id}/word` | [`create_app.conversation_report`](../../superagent/web/app.py#L1551) |  | session_id, message_id | 200, 422 |
| GET | `/api/conversations/{session_id}/settings` | [`create_app.conversation_settings`](../../superagent/web/app.py#L1484) |  | session_id | 200, 422 |
| PUT | `/api/conversations/{session_id}/settings` | [`create_app.update_conversation_settings`](../../superagent/web/app.py#L1499) | WebSetting | session_id | 200, 422 |
| PUT | `/api/dialog-history/archive` | [`register_dialog_history.archive_history`](../../superagent/web/dialog_history.py#L88) | Archive |  | 204, 422 |
| POST | `/api/dialog-history/attach` | [`register_dialog_history.attach_history`](../../superagent/web/dialog_history.py#L132) | Attach |  | 201, 422 |
| POST | `/api/dialog-history/compare` | [`register_branches.compare_variants`](../../superagent/web/branches.py#L236) | Compare |  | 200, 422 |
| GET | `/api/dialog-history/config` | [`register_dialog_history.history_search_config`](../../superagent/web/dialog_history.py#L93) |  |  | 200 |
| POST | `/api/dialog-history/fork` | [`register_branches.fork`](../../superagent/web/branches.py#L220) | Fork |  | 201, 422 |
| POST | `/api/dialog-history/search` | [`register_dialog_history.history_search`](../../superagent/web/dialog_history.py#L98) | Search |  | 200, 422 |
| POST | `/api/dialog-history/summary` | [`register_dialog_history.summarize_history`](../../superagent/web/dialog_history.py#L108) | Summarize |  | 200, 422 |
| POST | `/api/dialog-history/tree` | [`register_branches.tree`](../../superagent/web/branches.py#L229) | Source |  | 200, 422 |
| POST | `/api/exchange/authorize` | [`register_exchange.authorize_exchange`](../../superagent/web/exchange.py#L78) |  |  | 200 |
| POST | `/api/exchange/complete` | [`register_exchange.complete_exchange`](../../superagent/web/exchange.py#L104) | MicrosoftReturn |  | 200, 422 |
| POST | `/api/exchange/{source}/check` | [`register_exchange.check_exchange`](../../superagent/web/exchange.py#L128) |  | source | 200, 422 |
| GET | `/api/file-library` | [`register_file_library.library`](../../superagent/web/file_library.py#L185) |  |  | 200 |
| GET | `/api/file-library/documents` | [`register_file_comparison.documents`](../../superagent/web/file_comparison.py#L35) |  |  | 200 |
| GET | `/api/file-library/fingerprints` | [`register_file_library.fingerprints`](../../superagent/web/file_library.py#L181) |  |  | 200 |
| PUT | `/api/file-library/{file_id}` | [`register_file_library.change`](../../superagent/web/file_library.py#L190) | Change | file_id | 204, 422 |
| GET | `/api/files` | [`create_app.list_files`](../../superagent/web/app.py#L672) |  |  | 200 |
| POST | `/api/files` | [`create_app.upload_file`](../../superagent/web/app.py#L799) |  |  | 200 |
| POST | `/api/files/{file_id}/compare` | [`register_file_comparison.compare`](../../superagent/web/file_comparison.py#L47) | superagent__web__file_comparison__Comparison | file_id | 200, 422 |
| POST | `/api/files/{file_id}/compare/word` | [`register_file_comparison.export_word`](../../superagent/web/file_comparison.py#L56) | superagent__web__file_comparison__Comparison | file_id | 200, 422 |
| GET | `/api/files/{file_id}/download` | [`create_app.download_file`](../../superagent/web/app.py#L811) |  | file_id | 200, 422 |
| POST | `/api/files/{file_id}/editor/download` | [`register_file_versions.download_editor_version`](../../superagent/web/file_versions.py#L128) | EditorBatch | file_id | 200, 422 |
| POST | `/api/files/{file_id}/editor/versions` | [`register_file_versions.save_editor_version`](../../superagent/web/file_versions.py#L120) | EditorBatch | file_id | 201, 422 |
| GET | `/api/files/{file_id}/fragments/{index}` | [`create_app.file_fragment`](../../superagent/web/app.py#L872) |  | file_id, index, end | 200, 422 |
| GET | `/api/files/{file_id}/pdf` | [`create_app.download_office_pdf`](../../superagent/web/app.py#L815) |  | file_id | 200, 422 |
| GET | `/api/files/{file_id}/preview` | [`create_app.preview_photo`](../../superagent/web/app.py#L851) |  | file_id | 200, 422 |
| GET | `/api/files/{file_id}/result` | [`create_app.preview_result`](../../superagent/web/app.py#L856) |  | file_id, page | 200, 422 |
| POST | `/api/files/{file_id}/revision` | [`create_app.download_revision`](../../superagent/web/app.py#L863) | SelectionEdit | file_id | 200, 422 |
| GET | `/api/files/{file_id}/versions` | [`register_file_versions.file_versions`](../../superagent/web/file_versions.py#L107) |  | file_id | 200, 422 |
| POST | `/api/files/{file_id}/versions` | [`register_file_versions.save_version`](../../superagent/web/file_versions.py#L112) | SelectionEdit | file_id | 201, 422 |
| GET | `/api/guides/{name}` | [`register_agent_catalog.get_guide`](../../superagent/web/agent_catalog.py#L98) |  | name | 200, 422 |
| PUT | `/api/guides/{name}` | [`register_agent_catalog.save_guide`](../../superagent/web/agent_catalog.py#L117) | Guide | name, create_only, expected | 200, 422 |
| GET | `/api/guides/{name}/versions` | [`register_agent_catalog.guide_versions`](../../superagent/web/agent_catalog.py#L93) |  | name, number, before | 200, 422 |
| GET | `/api/images/{file_id}` | [`create_app.download_image`](../../superagent/web/app.py#L912) |  | file_id | 200, 422 |
| GET | `/api/knowledge` | [`create_app.knowledge_status`](../../superagent/web/app.py#L916) |  |  | 200 |
| GET | `/api/knowledge/collections` | [`create_app.knowledge_collections`](../../superagent/web/app.py#L921) |  |  | 200 |
| POST | `/api/knowledge/collections` | [`create_app.create_knowledge_collection`](../../superagent/web/app.py#L934) |  |  | 200, 422 |
| DELETE | `/api/knowledge/collections/{collection_id}` | [`create_app.delete_knowledge_collection`](../../superagent/web/app.py#L944) | Decision | collection_id | 200, 422 |
| GET | `/api/knowledge/collections/{collection_id}` | [`create_app.knowledge_collection`](../../superagent/web/app.py#L939) |  | collection_id | 200, 422 |
| DELETE | `/api/knowledge/collections/{collection_id}/documents/{file_id}` | [`create_app.forget_knowledge_file`](../../superagent/web/app.py#L969) | Decision | collection_id, file_id | 200, 422 |
| POST | `/api/knowledge/collections/{collection_id}/index` | [`create_app.index_knowledge_file`](../../superagent/web/app.py#L960) |  | collection_id | 200, 422 |
| POST | `/api/knowledge/collections/{collection_id}/note` | [`create_app.add_knowledge_note`](../../superagent/web/app.py#L975) |  | collection_id | 200, 422 |
| PUT | `/api/knowledge/config` | [`create_app.knowledge_config`](../../superagent/web/app.py#L951) | EmbeddingConfig |  | 200, 422 |
| GET | `/api/knowledge/graph` | [`create_app.knowledge_graph`](../../superagent/web/app.py#L926) |  | collection, offset | 200, 422 |
| POST | `/api/markdown/export` | [`register_agent_catalog.export`](../../superagent/web/agent_catalog.py#L76) |  |  | 200, 422 |
| POST | `/api/markdown/preview` | [`register_agent_catalog.preview`](../../superagent/web/agent_catalog.py#L72) | MarkdownDraft |  | 200, 422 |
| GET | `/api/mcp-connections` | [`register_mcp_connections.get_connections`](../../superagent/web/mcp_connections.py#L35) |  |  | 200 |
| POST | `/api/mcp-connections` | [`register_mcp_connections.create_connection`](../../superagent/web/mcp_connections.py#L39) |  |  | 201, 422 |
| DELETE | `/api/mcp-connections/{connection_id}` | [`register_mcp_connections.delete_connection`](../../superagent/web/mcp_connections.py#L79) |  | connection_id | 204, 422 |
| PUT | `/api/mcp-connections/{connection_id}` | [`register_mcp_connections.update_connection`](../../superagent/web/mcp_connections.py#L51) |  | connection_id | 200, 422 |
| POST | `/api/mcp-connections/{connection_id}/discover` | [`register_mcp_connections.refresh_connection`](../../superagent/web/mcp_connections.py#L62) |  | connection_id | 200, 422 |
| GET | `/api/memory/rules` | [`register_reuse.list_rules`](../../superagent/web/reuse.py#L33) |  |  | 200 |
| POST | `/api/memory/rules` | [`register_reuse.create_rule`](../../superagent/web/reuse.py#L59) | RuleDraft |  | 201, 422 |
| DELETE | `/api/memory/rules/{rule_id}` | [`register_reuse.delete_rule`](../../superagent/web/reuse.py#L67) |  | rule_id | 204, 422 |
| PUT | `/api/memory/rules/{rule_id}` | [`register_reuse.update_rule`](../../superagent/web/reuse.py#L63) | RuleDraft | rule_id | 200, 422 |
| GET | `/api/model-center` | [`register_center.overview`](../../superagent/web/model_center.py#L154) |  |  | 200 |
| GET | `/api/model-center/ner` | [`register_ner.versions`](../../superagent/web/ner.py#L61) |  |  | 200 |
| POST | `/api/model-center/ner` | [`register_ner.publish`](../../superagent/web/ner.py#L103) | Release |  | 200, 422 |
| POST | `/api/model-center/ner/restore` | [`register_ner.restore`](../../superagent/web/ner.py#L107) | Restore |  | 200, 422 |
| GET | `/api/model-center/ner/vault` | [`register_vault.read`](../../superagent/web/ner.py#L145) |  | data | 200, 422 |
| PUT | `/api/model-center/ner/vault` | [`register_vault.autosave`](../../superagent/web/ner.py#L158) | VaultWrite |  | 200, 422 |
| POST | `/api/model-center/ner/vault/remove` | [`register_vault.remove`](../../superagent/web/ner.py#L180) | VaultVersion |  | 200, 422 |
| DELETE | `/api/model-center/policy` | [`register_center.delete_policy`](../../superagent/web/model_center.py#L212) | Target |  | 200, 422 |
| PUT | `/api/model-center/policy` | [`register_center.put_policy`](../../superagent/web/model_center.py#L208) | superagent__web__model_center__Grant |  | 200, 422 |
| POST | `/api/model-center/reset` | [`register_center.reset`](../../superagent/web/model_center.py#L285) | Probe |  | 200, 422 |
| POST | `/api/model-center/test` | [`register_center.test_model`](../../superagent/web/model_center.py#L296) | Probe |  | 200, 422 |
| GET | `/api/notifications` | [`register_notifications.notification_settings`](../../superagent/web/notifications.py#L67) |  |  | 200 |
| PUT | `/api/notifications` | [`register_notifications.save_preferences`](../../superagent/web/notifications.py#L110) | Subscription |  | 200, 422 |
| POST | `/api/notifications/address` | [`register_notifications.verify_address`](../../superagent/web/notifications.py#L71) | Destination |  | 200, 422 |
| POST | `/api/notifications/address/verify` | [`register_notifications.confirm_address`](../../superagent/web/notifications.py#L91) | Verification |  | 200, 422 |
| GET | `/api/notifications/smtp` | [`register_notifications.smtp_settings`](../../superagent/web/notifications.py#L38) |  |  | 200 |
| PUT | `/api/notifications/smtp` | [`register_notifications.save_smtp`](../../superagent/web/notifications.py#L43) |  |  | 200, 422 |
| POST | `/api/notifications/smtp/test` | [`register_notifications.test_smtp`](../../superagent/web/notifications.py#L60) |  |  | 200 |
| GET | `/api/operations/runs` | [`create_app.operation_runs`](../../superagent/web/app.py#L1430) |  | scope, account | 200, 422 |
| GET | `/api/operations/tokens` | [`create_app.operation_tokens`](../../superagent/web/app.py#L1422) |  | scope, period, account, model | 200, 422 |
| GET | `/api/privacy/model` | [`create_app.privacy_model`](../../superagent/web/app.py#L2217) |  | project_id | 200, 422 |
| GET | `/api/privacy/ner` | [`register_ner.current`](../../superagent/web/ner.py#L54) |  |  | 200 |
| POST | `/api/privacy/redact` | [`create_app.redact_block`](../../superagent/web/app.py#L2254) | PrivacyBlock |  | 200, 422 |
| POST | `/api/privacy/restore` | [`create_app.restore_private_block`](../../superagent/web/app.py#L2258) | RestoreBlock |  | 200, 422 |
| POST | `/api/privacy/runs` | [`create_app.process_masked_document`](../../superagent/web/app.py#L2262) | MaskedDocumentRequest |  | 202, 422 |
| POST | `/api/privacy/word-events` | [`register_private_word.word_event`](../../superagent/web/private_word.py#L15) |  |  | 200 |
| GET | `/api/projects` | [`register_projects.projects`](../../superagent/web/projects.py#L141) |  |  | 200 |
| POST | `/api/projects` | [`register_projects.create`](../../superagent/web/projects.py#L154) | Project |  | 201, 422 |
| DELETE | `/api/projects/{key}` | [`register_projects.remove`](../../superagent/web/projects.py#L172) |  | key, revision | 200, 422 |
| PUT | `/api/projects/{key}` | [`register_projects.edit`](../../superagent/web/projects.py#L162) | ProjectUpdate | key | 200, 422 |
| GET | `/api/prompt-sharing` | [`register_prompts.sharing`](../../superagent/web/prompts.py#L92) |  |  | 200 |
| GET | `/api/prompt-sharing/{key}` | [`register_prompts.verify_access`](../../superagent/web/prompts.py#L114) |  | key | 200, 422 |
| GET | `/api/prompts` | [`register_prompts.prompts`](../../superagent/web/prompts.py#L152) |  |  | 200 |
| POST | `/api/prompts` | [`register_prompts.create`](../../superagent/web/prompts.py#L180) | Prompt |  | 201, 422 |
| DELETE | `/api/prompts/{key}` | [`register_prompts.remove`](../../superagent/web/prompts.py#L188) |  | key, version | 200, 422 |
| PUT | `/api/prompts/{key}` | [`register_prompts.edit`](../../superagent/web/prompts.py#L184) | PromptEdit | key | 200, 422 |
| PUT | `/api/prompts/{key}/sharing` | [`register_prompts.publish`](../../superagent/web/prompts.py#L124) | Audience | key | 200, 422 |
| GET | `/api/prompts/{key}/versions` | [`register_prompts.versions`](../../superagent/web/prompts.py#L158) |  | key | 200, 422 |
| GET | `/api/provider-presets` | [`create_app.provider_presets`](../../superagent/web/app.py#L1057) |  |  | 200 |
| GET | `/api/providers/capabilities` | [`create_app.provider_capabilities`](../../superagent/web/app.py#L1062) |  |  | 200 |
| POST | `/api/providers/models` | [`create_app.discover_models`](../../superagent/web/app.py#L1209) |  |  | 200, 422 |
| POST | `/api/providers/models/save` | [`create_app.persist_discovered_models`](../../superagent/web/app.py#L1251) |  |  | 200, 422 |
| POST | `/api/providers/test` | [`create_app.test_provider`](../../superagent/web/app.py#L1189) |  |  | 200, 422 |
| GET | `/api/quick-actions` | [`register_quick_actions.get_actions`](../../superagent/web/quick_actions.py#L127) |  |  | 200 |
| POST | `/api/quick-actions` | [`register_quick_actions.add_action`](../../superagent/web/quick_actions.py#L131) | QuickAction |  | 201, 422 |
| PUT | `/api/quick-actions` | [`register_quick_actions.save_actions`](../../superagent/web/quick_actions.py#L144) | QuickActionsUpdate |  | 200, 422 |
| PUT | `/api/quick-actions/category` | [`register_quick_actions.update_category`](../../superagent/web/quick_actions.py#L154) | CategoryUpdate |  | 200, 422 |
| GET | `/api/releases` | [`register_release_routes.list_releases`](../../superagent/web/release_routes.py#L64) |  |  | 200 |
| POST | `/api/releases` | [`register_release_routes.start_release`](../../superagent/web/release_routes.py#L76) | ReleaseLaunch |  | 202, 422 |
| GET | `/api/releases/options/confluence/pages` | [`register_release_routes.list_parent_pages`](../../superagent/web/release_routes.py#L101) |  | space, cursor, q | 200, 422 |
| GET | `/api/releases/options/{source}` | [`register_release_routes.list_options`](../../superagent/web/release_routes.py#L94) |  | source, project, cursor, q | 200, 422 |
| GET | `/api/releases/{run_id}` | [`register_release_routes.release_run`](../../superagent/web/release_routes.py#L107) |  | run_id | 200, 422 |
| POST | `/api/releases/{run_id}/edit` | [`register_release_routes.edit_preview`](../../superagent/web/release_routes.py#L134) | ReviewId | run_id | 200, 422 |
| POST | `/api/releases/{run_id}/preview` | [`register_release_routes.prepare_preview`](../../superagent/web/release_routes.py#L112) | ReleaseDraft | run_id | 200, 422 |
| POST | `/api/releases/{run_id}/publish` | [`register_release_routes.confirm_publish`](../../superagent/web/release_routes.py#L143) | PublishDecision | run_id | 202, 422 |
| POST | `/api/reuse-answer` | [`register_reuse.reuse_answer`](../../superagent/web/reuse.py#L76) | ReuseRequest |  | 200, 422 |
| GET | `/api/schedules` | [`create_app.schedules`](../../superagent/web/app.py#L643) |  |  | 200 |
| POST | `/api/schedules` | [`create_app.add_schedule`](../../superagent/web/app.py#L647) | Schedule |  | 200, 422 |
| DELETE | `/api/schedules/{id_}` | [`create_app.delete_schedule`](../../superagent/web/app.py#L662) |  | id_ | 200, 422 |
| PUT | `/api/schedules/{id_}` | [`create_app.edit_schedule`](../../superagent/web/app.py#L652) | Schedule | id_ | 200, 422 |
| POST | `/api/schedules/{id_}/toggle` | [`create_app.toggle_schedule`](../../superagent/web/app.py#L657) | Decision | id_ | 200, 422 |
| GET | `/api/sessions/{agent}` | [`create_app.sessions`](../../superagent/web/app.py#L1559) |  | agent | 200, 422 |
| GET | `/api/sessions/{agent}/{session_id}` | [`create_app.history`](../../superagent/web/app.py#L1564) |  | agent, session_id | 200, 422 |
| GET | `/api/sessions/{agent}/{session_id}/memory` | [`create_app.get_agent_memory_settings`](../../superagent/web/app.py#L1578) |  | agent, session_id | 200, 422 |
| PUT | `/api/sessions/{agent}/{session_id}/memory` | [`create_app.update_agent_memory_settings`](../../superagent/web/app.py#L1582) | WebSetting | agent, session_id | 200, 422 |
| PUT | `/api/sessions/{agent}/{session_id}/messages/{message_id}/feedback` | [`create_app.agent_feedback`](../../superagent/web/app.py#L1586) | Feedback | agent, session_id, message_id | 200, 422 |
| GET | `/api/sessions/{agent}/{session_id}/messages/{message_id}/pdf` | [`create_app.agent_pdf`](../../superagent/web/app.py#L1596) |  | agent, session_id, message_id | 200, 422 |
| GET | `/api/sessions/{agent}/{session_id}/messages/{message_id}/word` | [`create_app.agent_report`](../../superagent/web/app.py#L1591) |  | agent, session_id, message_id | 200, 422 |
| GET | `/api/settings` | [`create_app.settings`](../../superagent/web/app.py#L1052) |  |  | 200 |
| PUT | `/api/settings` | [`create_app.save_settings`](../../superagent/web/app.py#L1068) |  |  | 200, 422 |
| GET | `/api/shared-agents` | [`create_app.list_shared_agents`](../../superagent/web/app.py#L998) |  |  | 200 |
| POST | `/api/shared-agents` | [`create_app.publish_agent`](../../superagent/web/app.py#L1013) | PublicationDraft |  | 200, 422 |
| DELETE | `/api/shared-agents/{id_}` | [`create_app.unpublish_agent`](../../superagent/web/app.py#L1037) |  | id_ | 200, 422 |
| PUT | `/api/shared-agents/{id_}/audience` | [`create_app.shared_agent_audience`](../../superagent/web/app.py#L1028) | AudienceDraft | id_ | 200, 422 |
| POST | `/api/skills/test` | [`create_app.test_skill`](../../superagent/web/app.py#L1384) | SkillTest |  | 200, 422 |
| GET | `/api/skills/{name}` | [`create_app.get_skill`](../../superagent/web/app.py#L1371) |  | name | 200, 422 |
| PUT | `/api/skills/{name}` | [`create_app.save_skill`](../../superagent/web/app.py#L1376) | SkillDraft | name | 200, 422 |
| GET | `/api/smart-folders` | [`register_smart_folders.list_folders`](../../superagent/web/smart_folders.py#L145) |  |  | 200 |
| POST | `/api/smart-folders` | [`register_smart_folders.create_folder`](../../superagent/web/smart_folders.py#L149) | FolderName |  | 200, 422 |
| DELETE | `/api/smart-folders/{folder}` | [`register_smart_folders.delete_folder`](../../superagent/web/smart_folders.py#L157) |  | folder | 200, 422 |
| PUT | `/api/smart-folders/{folder}` | [`register_smart_folders.rename_folder`](../../superagent/web/smart_folders.py#L153) | FolderName | folder | 200, 422 |
| POST | `/api/smart-folders/{folder}/ask` | [`register_smart_folders.ask`](../../superagent/web/smart_folders.py#L122) | FolderQuestion | folder | 200, 422 |
| GET | `/api/smart-folders/{folder}/files` | [`register_smart_folders.documents`](../../superagent/web/smart_folders.py#L162) |  | folder, offset | 200, 422 |
| POST | `/api/smart-folders/{folder}/files` | [`register_smart_folders.add_documents`](../../superagent/web/smart_folders.py#L166) | FolderFiles | folder | 200, 422 |
| DELETE | `/api/smart-folders/{folder}/files/{file}` | [`register_smart_folders.remove_document`](../../superagent/web/smart_folders.py#L171) |  | folder, file | 200, 422 |
| GET | `/api/smart-folders/{folder}/graph` | [`register_smart_folders.graph`](../../superagent/web/smart_folders.py#L190) |  | folder, offset | 200, 422 |
| GET | `/api/smart-folders/{folder}/index` | [`register_smart_folders.get_index`](../../superagent/web/smart_folders.py#L176) |  | folder | 200, 422 |
| PUT | `/api/smart-folders/{folder}/index` | [`register_smart_folders.set_index`](../../superagent/web/smart_folders.py#L180) | IndexRule | folder | 200, 422 |
| GET | `/api/smart-folders/{folder}/review` | [`register_smart_folders.get_rule`](../../superagent/web/smart_folders.py#L195) |  | folder | 200, 422 |
| PUT | `/api/smart-folders/{folder}/review` | [`register_smart_folders.set_rule`](../../superagent/web/smart_folders.py#L199) | ReviewRule | folder | 200, 422 |
| POST | `/api/studio/compare/preview` | [`register_studio.compare_preview`](../../superagent/web/studio.py#L209) | superagent__web__studio__Comparison |  | 200, 422 |
| POST | `/api/studio/preview` | [`register_studio.preview`](../../superagent/web/studio.py#L203) | Trial |  | 200, 422 |
| POST | `/api/studio/run` | [`register_studio.run`](../../superagent/web/studio.py#L234) | TrialRun |  | 200, 422 |
| POST | `/api/studio/run/{request_id}/cancel` | [`register_studio.cancel`](../../superagent/web/studio.py#L195) |  | request_id | 200, 422 |
| GET | `/api/team/{kind}` | [`register_team.catalog`](../../superagent/web/team.py#L19) |  | kind | 200, 422 |
| PUT | `/api/team/{kind}/{key}` | [`register_team.publish`](../../superagent/web/team.py#L30) | superagent__web__team__Grant | kind, key | 200, 422 |
| POST | `/api/temporary-chat` | [`register_temporary.temporary`](../../superagent/web/temporary.py#L64) | TemporaryRequest |  | 200, 422 |
| POST | `/api/transcription` | [`register_transcription.transcribe`](../../superagent/web/transcription.py#L280) |  |  | 200 |
| POST | `/api/transcription/chunk` | [`register_transcription.chunk`](../../superagent/web/transcription.py#L296) |  |  | 200 |
| POST | `/api/transcription/events` | [`register_transcription.event`](../../superagent/web/transcription.py#L268) |  |  | 200 |
| POST | `/api/transcription/recognize` | [`register_transcription.recognize`](../../superagent/web/transcription.py#L327) | Decode |  | 200, 422 |
| POST | `/api/transcription/release` | [`register_transcription.release`](../../superagent/web/transcription.py#L333) | Handle |  | 200, 422 |
| POST | `/api/transcription/start` | [`register_transcription.start`](../../superagent/web/transcription.py#L285) | Start |  | 200, 422 |
| GET | `/api/user-groups` | [`create_app.list_user_groups`](../../superagent/web/app.py#L623) |  |  | 200 |
| POST | `/api/user-groups` | [`register_center.create_group`](../../superagent/web/model_center.py#L277) | GroupEdit |  | 200, 422 |
| GET | `/api/user-groups/model-options` | [`register_center.group_options`](../../superagent/web/model_center.py#L273) |  | group_id | 200, 422 |
| DELETE | `/api/user-groups/{group_id}` | [`create_app.delete_user_group`](../../superagent/web/app.py#L628) |  | group_id | 200, 422 |
| PUT | `/api/user-groups/{group_id}` | [`register_center.update_group`](../../superagent/web/model_center.py#L281) | GroupEdit | group_id | 200, 422 |
| GET | `/api/users` | [`create_app.list_users`](../../superagent/web/app.py#L618) |  |  | 200 |
| POST | `/api/users` | [`create_app.create_user`](../../superagent/web/app.py#L609) |  |  | 200, 422 |
| POST | `/api/users/manage` | [`create_app.manage_user`](../../superagent/web/app.py#L634) |  |  | 200, 422 |
| POST | `/api/users/reset-2fa` | [`create_app.reset_two_factor`](../../superagent/web/app.py#L601) |  |  | 200, 422 |
| GET | `/api/users/{user_id}/budget` | [`register_budgets.get_ceiling`](../../superagent/web/budgets.py#L70) |  | user_id | 200, 422 |
| PUT | `/api/users/{user_id}/budget` | [`register_budgets.set_ceiling`](../../superagent/web/budgets.py#L74) | Ceiling | user_id | 200, 422 |
| GET | `/api/users/{user_id}/models` | [`register_center.get_user_models`](../../superagent/web/model_center.py#L238) |  | user_id | 200, 422 |
| PUT | `/api/users/{user_id}/models` | [`register_center.set_user_models`](../../superagent/web/model_center.py#L242) | UserModels | user_id | 200, 422 |
| GET | `/api/v1/agents` | [`register_client_api.list_agents`](../../superagent/web/client_api.py#L70) |  |  | 200 |
| GET | `/api/v1/models` | [`register_client_api.list_models`](../../superagent/web/client_api.py#L75) |  |  | 200 |
| GET | `/api/v1/outlook/agents` | [`register_chat_drafts.outlook_agents`](../../superagent/web/chat_drafts.py#L176) |  |  | 200 |
| POST | `/api/v1/outlook/analyze` | [`register_outlook_addin.analyze`](../../superagent/web/outlook_addin.py#L75) | MailAnalysis |  | 200, 422 |
| POST | `/api/v1/outlook/drafts` | [`register_chat_drafts.mail_draft`](../../superagent/web/chat_drafts.py#L188) | MailDraft |  | 201, 422 |
| GET | `/api/v1/outlook/models` | [`register_outlook_addin.outlook_models`](../../superagent/web/outlook_addin.py#L71) |  |  | 200 |
| POST | `/api/v1/runs` | [`register_client_api.start_run`](../../superagent/web/client_api.py#L134) | ClientRun |  | 202, 422 |
| GET | `/api/v1/runs/{run_id}` | [`register_client_api.read_run`](../../superagent/web/client_api.py#L138) |  | run_id | 200, 422 |
| POST | `/api/v1/runs/{run_id}/cancel` | [`register_client_api.cancel_run`](../../superagent/web/client_api.py#L142) |  | run_id | 200, 422 |
| GET | `/api/v1/vscode/agents` | [`register_vscode.list_agents`](../../superagent/web/vscode.py#L77) |  |  | 200 |
| POST | `/api/v1/vscode/drafts` | [`register_chat_drafts.code_draft`](../../superagent/web/chat_drafts.py#L193) |  |  | 201, 422 |
| POST | `/api/v1/vscode/runs` | [`register_vscode.start_run`](../../superagent/web/vscode.py#L82) |  |  | 202, 422 |
| GET | `/api/v1/vscode/runs/{run_id}` | [`create_app.poll_chat`](../../superagent/web/app.py#L1716) |  | run_id, after | 200, 422 |
| POST | `/api/v1/vscode/runs/{run_id}/cancel` | [`create_app.cancel_poll_chat`](../../superagent/web/app.py#L1783) |  | run_id | 200, 422 |
| GET | `/api/v1/word/agents` | [`register_client_api.word_agents`](../../superagent/web/client_api.py#L110) |  |  | 200 |
| POST | `/api/v1/word/disconnect` | [`register_word_addin.word_disconnect`](../../superagent/web/word_addin.py#L85) |  |  | 200 |
| POST | `/api/v1/word/drafts` | [`register_chat_drafts.word_draft`](../../superagent/web/chat_drafts.py#L181) | WordReview |  | 201, 422 |
| POST | `/api/v1/word/files` | [`create_app.upload_word_file`](../../superagent/web/app.py#L893) |  |  | 201 |
| POST | `/api/v1/word/files/selection` | [`create_app.upload_word_selection`](../../superagent/web/app.py#L897) | WordSelection |  | 201, 422 |
| GET | `/api/v1/word/files/{file_id}/download` | [`create_app.download_word_file`](../../superagent/web/app.py#L907) |  | file_id | 200, 422 |
| POST | `/api/v1/word/pair` | [`register_word_addin.word_pair`](../../superagent/web/word_addin.py#L76) |  |  | 201 |
| POST | `/api/v1/word/runs` | [`register_client_api.start_word_review`](../../superagent/web/client_api.py#L116) | WordReview |  | 202, 422 |
| GET | `/api/v1/word/runs/{run_id}` | [`create_app.poll_word_run`](../../superagent/web/app.py#L1792) |  | run_id | 200, 422 |
| POST | `/api/v1/word/runs/{run_id}/cancel` | [`create_app.cancel_word_run`](../../superagent/web/app.py#L1797) |  | run_id | 200, 422 |
| POST | `/api/v1/word/runs/{run_id}/confirmations/{approval_id}` | [`create_app.confirm_word_run`](../../superagent/web/app.py#L1678) | Decision | run_id, approval_id | 200, 422 |
| GET | `/api/workspace` | [`create_app.workspace`](../../superagent/web/app.py#L1315) |  |  | 200 |
| GET | `/auth/keycloak/callback` | [`create_app.index`](../../superagent/web/app.py#L2281) |  |  | 200 |
| GET | `/exchange/callback` | [`register_exchange.exchange_callback`](../../superagent/web/exchange.py#L73) |  |  | 200 |
| GET | `/google-workspace/callback` | [`register_google_cloud.google_callback`](../../superagent/web/google_cloud.py#L31) |  | state, code, error | 200, 422 |
| GET | `/outlook/manifest.xml` | [`register_outlook_addin.outlook_manifest`](../../superagent/web/outlook_addin.py#L52) |  |  | 200 |
| GET | `/outlook/panel` | [`register_outlook_addin.outlook_panel`](../../superagent/web/outlook_addin.py#L67) |  |  | 200 |
| GET | `/sw.js` | [`create_app.worker`](../../superagent/web/app.py#L2275) |  |  | 200 |
| GET | `/word/aiagent-word.zip` | [`register_word_addin.word_install_pack`](../../superagent/web/word_addin.py#L59) |  |  | 200 |
| GET | `/word/manifest.xml` | [`register_word_addin.word_manifest`](../../superagent/web/word_addin.py#L52) |  |  | 200 |
| GET | `/word/panel` | [`register_word_addin.word_panel`](../../superagent/web/word_addin.py#L72) |  |  | 200 |
