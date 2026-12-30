# rev0.335　五正本への反映

受入基底 rev0.334 の444規則のIDと担当文書を維持し、25件を改訂しました。[規則差分](../admin/REV0.335_RULE_DELTA.json) には変更前後の本文の照合値を、[要求追跡表](../admin/REV0.335_REQUIREMENT_TRACEABILITY.json) には各要求と担当文書の対応を収録しています。

通常時の旧版の再利用と、事前登録した別票への未決情報の保存を仕様に含めました。台帳行への予約の統合、完了通知、再起動時の旧複製の利用については、試作の評価条件と適用範囲を記録しています。[実行条件と手順](REV0.335_SPECIFICATION_JP.md) で区別を確認できます。

| 要求 | 担当文書と規則 | 変更点 |
| --- | --- | --- |
| REV335-01 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.ACCEPTANCE.LIVE_EVIDENCE_LEDGER` | 比較には独立した試験用台帳を使い、同じ初期状態から通常時と再起動直後を別々に測る。旧版の再利用、軽量な別票、台帳統合、完了通知を切り分け、併せて変えた条件を明記する。反復数、各試行の値、ばらつきを報告し、単発の差から恒常的な短縮率を推定しない。 |
| REV335-02 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.PREPROCESS.EXTERNAL_ORCHESTRATOR_BOUNDARY` | 完了通知の試作では、取得処理の終了、入力待ちの子が書き出した要求、親が返信すべき版情報を区別する。監視開始後に到着済みの要求も確認し、通知の欠落や重複に備える。通知を契機に対象と内容を検査し、通知だけでは保存や照合を承認しない。この方式は試験に限る。 |
| REV335-03 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.PREPROCESS.VERSION_PINNED_TRANSACTION` | 通常時の旧チェックポイントを再検査するときだけ、同じ受付で検証した複製を一度利用できる。保存先と版固有の実体を再照会し、手元の属性・長さ・内容を再検証する。更新で返った識別子と版から独立に取得した新版を検査する工程は省かない。 |
| REV335-04 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.RUNTIME.BINDING_STATE_MACHINE` | 確定済みのチェックポイントと処理中の予約を分ける構成では、会話に対応する二つの保存先と導入時の版の組を固定する。予約が進んで対応する確定版がまだない間は未決として扱う。対応する予約を検証した処理だけが確定版を進められる。組の不一致、識別子の変更、片方の欠落があれば進行を止める。 |
| REV335-05 | [DESIGNDOC](../prompt/PEOS_CURRENT_DESIGNDOC_JP.md) · `DESIGN.TIME.VERSIONED_APPEND_IDEMPOTENCY_MODEL` | 同じイベントを複数のホストが処理するときは、予約と台帳をそれぞれ確認済みの版を条件に更新する。競合した側は新しい版を無条件に採用して再試行せず、既存の記録を照会する。確定済みの再配送では追記・再生成・確定版の書換えを行わない。 |
| REV335-06 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.PREPROCESS.EIGHT_PASS_THEN_FAIL` | 合成例。通常時に旧版を一度取得し、二度目の照会で版だけ、実体だけ、または手元の同じ長さの内容だけを変える。いずれも旧複製を使った更新を止める。変更がない対照例でも更新後の新版は独立に取得する。 |
| REV335-07 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.RESTORE.SOURCE_SYNC_ONLY_NO_REPLAY` | 合成例。空の作業先に確定済みの会話を復元し、発言を逆順に再配送しても、追記と再生成はともにゼロ。別の例で未決の票と追記済みの台帳だけを残して中断すると、古い確定点から同じ発言をやり直さず、照合が済むまで保留する。 |
| REV335-08 | [LOG_ANTHOLOGY](../prompt/PEOS_CURRENT_LOG_ANTHOLOGY_JP.md) · `FIXTURE.TIME.LEDGER_A_TO_J` | 合成例。同じ会話の一発言を二つのホストに同時に渡す。受理する台帳行は一件に限る。確定後に同じ本文を別の受信イベントとして渡すと、新しい一件として扱う。台帳の末尾が別会話に属しても、処理票と応答全文の組は元の会話に保つ。 |
| REV335-09 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) · `PHILOSOPHY.PREPROCESS.NEAR_PASS_IS_FAIL` | 所要時間の目標と処理の正しさを別々に判定する。待ちを減らせても、二重追記の防止、再取得照合、三役の合議、生成側の受領、確定後の復帰のいずれかを確認できなければ、速度だけを理由に採用しない。 |
| REV335-10 | [PAPER](../prompt/PEOS_CURRENT_PAPER_JP.md) · `PHILOSOPHY.RUNTIME.READ_IS_NOT_BIND` | 通常時の重複取得を抑える手順と軽量な別票を今回の仕様に含める。台帳行への予約の統合、完了通知による待機の解除、再起動直後の複製利用は隔離試作に限る。試作の計測、仕様への採用、個々の環境への反映、公開はそれぞれ確認する。 |
| REV335-11 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.BINDING.POSITIVE_EVIDENCE_BOOT_GATE` | 通常時の判定には、認証済みの会話との対応と処理開始前から存在する検証可能な状態を要する。コードの存在だけでは判定しない。登録済みの会話で作業先や状態が失われた場合は、信頼済みの保存先から復元し、旧版の取得を複製で代替しない。 |
| REV335-12 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.MAGI.DELTA_ONLY` | 保存と合議を並行させる場合も、対象の依頼と台帳の照合結果を確認してから三役の所見を採用する。保存の短縮、待機解除、軽量票の作成を、合議や生成側の受領が済んだ根拠に使わない。 |
| REV335-13 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.PREPROCESS.NEW_FILE_ID_READBACK` | 旧版の再利用を、更新済みの台帳、処理中の別票、確定済みチェックポイントの再取得に使わない。それぞれ更新結果の識別子と版を確認し、別に取得した新版の長さ、全バイトと照合値を検証する。圧縮した台帳は展開後も照合する。 |
| REV335-14 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.PREPROCESS.PRE_FINAL_BARRIER` | 今回の依頼に対する三役の所見を含む入力と、生成側が実際に受け取った内容から計算した照合値を突き合わせる。処理開始時の予約、生成依頼の受領、応答検査後の確定記録、利用者の画面表示を別々に扱う。 |
| REV335-15 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME.TIME.LEDGER_IDEMPOTENT_VERSIONED_APPEND` | 軽量な別票を使う場合、台帳の更新前に会話と受信イベント、依頼、基点となる台帳と確定版に対応した予約を版指定で保存し、再取得して照合する。台帳の更新後に中断した場合は予約と保存済みの記録を照会し、確定の有無が判明するまで再送しない。 |
| REV335-16 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PRE_001` | 通常時の旧版を再利用する前に、保存先、ファイルID、版、版固有の識別子、長さを再照会する。手元の実体と属性、長さ、内容の照合値も再確認し、同じ受付の二度目の検査に限って別の複製を使う。不一致のまま更新しない。新規登録、再起動直後、更新後の照合では独立取得を維持する。 |
| REV335-17 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PRE_003` | 事前登録した別票を使う構成では、台帳の更新前に未決の予約を別票へ版指定で保存し、独立に再取得して照合する。確定版と予約の対応を復帰時にも確認し、未決の期間は旧確定版からの自動実行を止める。登録した別票を確認できない場合は全量保存へ切り替えて処理を続けない。 |
| REV335-18 | [RUNTIME_GUARD](../prompt/PEOS_CURRENT_RUNTIME_GUARD_JP.md) · `RUNTIME_GUARD.REV315.PUB_001` | 公開資料には一般化した保存手順、再利用の条件、合成台帳での検証方法を収める。実会話の内容、保存先の対応表、処理票、チェックポイントと試験用の接続情報は含めない。試作を既定の動作として案内しない。 |
| REV335-19 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.AUTHORITY.PRECEDENCE` | 現行正本と詳細参照を rev0.335、承認済みの基準版を rev0.334 とする。 |
| REV335-20 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.DEGRADATION.RESTART_FAIL_CLOSED` | 通常時の再利用条件が失われた場合、確認できない複製に依存して処理を続けない。既に更新を送った可能性があれば、保存先で対象の版と記録を照合するまで未決とし、旧確定点から追記や生成を繰り返さない。 |
| REV335-21 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.RELEASE.RC_NOT_OPERATIVE` | 所有者の今回の仕様化命令と継続指示に基づき rev0.335 を正式採用する。試作の導入、公開、マージは別に判定する。 |
| REV335-22 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.REVISION.AUTO_INCREMENT_AUTHORITY` | 直前の正式正本 rev0.334 から rev0.335 へ一度だけ進め、同じ依頼の再試行で再採番しない。 |
| REV335-23 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.LEDGER_COVERAGE_TYPED_AUDIT` | 前処理の計測区間は共通受付の開始から生成依頼の受領までとし、再起動直後は状態の復元時間を含める。旧版の取得、版照会、保存、新版の再取得、結果の検知を識別し、重なる区間を二重加算しない。応答後の確定と端末への表示は別に測る。 |
| REV335-24 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.PERSISTENT_TURN_LEDGER_CONTRACT` | 通常時の旧チェックポイントの重複取得を抑えられるのは、その都度同じ版と内容を再確認できる範囲に限る。処理中の情報を小さな別票に保存する構成では、前回の確定記録を維持し、未決の票を確定応答や次の発言へ渡す処理票と混同しない。 |
| REV335-25 | [SPEC](../prompt/PEOS_CURRENT_SPEC_JP.md) · `SPEC.TIME.PER_TURN_TRANSACTION_ATOMICITY` | 同じ会話で直前に確定した処理票と最終応答全文を、元の発言と対応させて一度だけ引き継ぐ。同文の新規発言と同一イベントの再配送を識別し、受付時刻の欠落を後続の処理時刻で埋めない。 |
