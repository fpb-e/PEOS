# 公開用ZIPのダウンロード

**[rev0.335 公開ZIPをダウンロード](https://raw.githubusercontent.com/fpb-e/PEOS/97df4721cd48299955910c2ab8c4648ad82ccd92/downloads/PEOS_GITHUB_PACKAGE_rev0.335.zip)**

## rev0.335 の変更と検証

通常の受付で、同一の旧チェックポイントを再検査する場合に限り、確認済みのコピーを一度利用できます。別票を使うときはホストに保存先を事前登録します。更新した新版は独立に取得して全バイトを確認します。処理票の台帳統合と完了通知は試作の段階です。

配布版は444規則のうち25件を改訂しました。ZIP内に五正本と参照実装、試験、直前一世代の正本と採用記録を収録しています。この配布更新ではリポジトリ直下の展開ソースはrev0.334のままです。版を混在させず、rev0.335のZIPを別の空の場所に展開し、展開先直下で確認してください。

```sh
python3 -B tools/validate_rev0_335.py --json
node --test tests/test_library_mailbox.js
```

配布物でPython 928件、Node.js 8件が通過しました。モデルの独立試験や各利用者の実環境での接続は検証範囲に含みません。

## 保存版一覧

| 版 | ダウンロード | サイズ |
|---|---|---|
| rev0.335（現行正本） | [PEOS_GITHUB_PACKAGE_rev0.335.zip](https://raw.githubusercontent.com/fpb-e/PEOS/97df4721cd48299955910c2ab8c4648ad82ccd92/downloads/PEOS_GITHUB_PACKAGE_rev0.335.zip) | 1,244,549 bytes |
| rev0.334（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.334.zip](https://raw.githubusercontent.com/fpb-e/PEOS/f0f5610f7198f7b5e1a4e95966c8aeebbb6bae10/downloads/PEOS_GITHUB_PACKAGE_rev0.334.zip) | 1,215,457 bytes |
| rev0.333（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.333.zip](https://raw.githubusercontent.com/fpb-e/PEOS/2aa919a34ac88886ba8bc1f78510802886dbf2b7/downloads/PEOS_GITHUB_PACKAGE_rev0.333.zip) | 1,116,730 bytes |
| rev0.332（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.332.zip](https://raw.githubusercontent.com/fpb-e/PEOS/77654bfa905018e5d23f864292f5969b837ccbf1/downloads/PEOS_GITHUB_PACKAGE_rev0.332.zip) | 1,086,014 bytes |
| rev0.331（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.331.zip](https://raw.githubusercontent.com/fpb-e/PEOS/e8795daf69f8474369846c512ef36b1eb91a8ef7/downloads/PEOS_GITHUB_PACKAGE_rev0.331.zip) | 1,055,054 bytes |
| rev0.330（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.330.zip](https://raw.githubusercontent.com/fpb-e/PEOS/40353bc54b1f04ab2d07abd21f3e66d1cd3d1c57/downloads/PEOS_GITHUB_PACKAGE_rev0.330.zip) | 1,031,195 bytes |
| rev0.329（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.329.zip](https://raw.githubusercontent.com/fpb-e/PEOS/fc1f87dd64054774a5ef1d8d3a87a972467b6124/downloads/PEOS_GITHUB_PACKAGE_rev0.329.zip) | 1,006,364 bytes |
| rev0.328（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.328.zip](https://raw.githubusercontent.com/fpb-e/PEOS/95320708fde96b0c4cddfb90dc92f9ec545db416/downloads/PEOS_GITHUB_PACKAGE_rev0.328.zip) | 913,993 bytes |
| rev0.327（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.327.zip](https://raw.githubusercontent.com/fpb-e/PEOS/ec6b61289c7497309689d6b75bc284c5e3831e74/downloads/PEOS_GITHUB_PACKAGE_rev0.327.zip) | 836,585 bytes |
| rev0.326（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.326.zip](https://raw.githubusercontent.com/fpb-e/PEOS/8c6a6e9408c21629b03af5ed498a955a4c59ebff/downloads/PEOS_GITHUB_PACKAGE_rev0.326.zip) | 802,335 bytes |
| rev0.325（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.325.zip](https://raw.githubusercontent.com/fpb-e/PEOS/aba5ffa65c1268d28d512fc11db613149177eded/downloads/PEOS_GITHUB_PACKAGE_rev0.325.zip) | 763,230 bytes |
| rev0.324（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.324.zip](https://raw.githubusercontent.com/fpb-e/PEOS/520620b495f81b90d92e04bfda4d669c7b88514e/downloads/PEOS_GITHUB_PACKAGE_rev0.324.zip) | 729,863 bytes |
| rev0.323（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.323.zip](https://raw.githubusercontent.com/fpb-e/PEOS/d67f3c5140406dd6c363170076fcabc7fd5ca330/downloads/PEOS_GITHUB_PACKAGE_rev0.323.zip) | 711,917 bytes |
| rev0.322（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.322.zip](https://raw.githubusercontent.com/fpb-e/PEOS/f430bcca23f9e52f491ed7bd9206296bfdc5380c/downloads/PEOS_GITHUB_PACKAGE_rev0.322.zip) | 681,319 bytes |
| rev0.321（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.321.zip](https://raw.githubusercontent.com/fpb-e/PEOS/fdc62c840fbe2a0f8338d737e2ffc50a82e627e4/downloads/PEOS_GITHUB_PACKAGE_rev0.321.zip) | 652,223 bytes |
| rev0.320（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.320.zip](https://raw.githubusercontent.com/fpb-e/PEOS/acebab3182ec1be87e6af4c947d7da8100c25151/downloads/PEOS_GITHUB_PACKAGE_rev0.320.zip) | 756,266 bytes |
| rev0.319（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.319.zip](https://raw.githubusercontent.com/fpb-e/PEOS/040254275e844c8ecc44781ac63dbca1dd30e53b/downloads/PEOS_GITHUB_PACKAGE_rev0.319.zip) | 711,040 bytes |
| rev0.318（公開済み保管版） | [PEOS_GITHUB_PACKAGE_rev0.318.zip](https://raw.githubusercontent.com/fpb-e/PEOS/a25810f3b214e2387d5d2158615c2961af597227/downloads/PEOS_GITHUB_PACKAGE_rev0.318.zip) | 660,977 bytes |

現行正本はrev0.335、受入基底はrev0.334です。ZIPを添付し、「REINJECT_FIRST.txtに従って、今の分体に適用して」と送ります。

同梱履歴はrev0.334の一世代です。各配布ZIPのファイル名とSHA-256は [SHA256SUMS](SHA256SUMS) で照合できます。

```text
8f2ceb2d2665961a809e109d5980cc0bdc93417e456aff450c61133a7cf5a331  PEOS_GITHUB_PACKAGE_rev0.335.zip
```

[インストールマニュアル](../README.md#インストールマニュアル)
