# YubiKey 硬件审计（脱敏版）

[CMS 主方案](YUBIKEY-ARTIFACT-ENCRYPTION-DESIGN.md) · [跟踪 #331](https://github.com/billradar/rustdesk-custom/issues/331)

本次使用随机样本验证硬件与软件互操作性，未导出硬件私钥。

| 测试 | 结果 | 证据范围 |
|---|---|---|
| PIV 9D P-384 | 通过 | OpenSC 的 CKM_ECDH1_DERIVE 返回 48 字节，与独立软件计算结果一致。仅比较结果，不公开秘密。 |
| Windows CMS 加密 | 通过 | 1 MiB 随机样本生成 DER AuthEnvelopedData，使用 AES-256-GCM 和 AES-256-KW。 |
| ARM64 CMS 解密 | 受阻 | 测试的 PKCS#11 Provider 能加载密钥管理器，未暴露所需 ECDH 密钥交换，端到端解密未通过。 |
| OpenPGP | 有条件通过 | 交互环境完成解密。冷启动及与签名服务并发仍待验证。 |

**需要重测 KDF**。已有 CMS 样本使用 `dhSinglePass-stdDH-sha1kdf-scheme`。后续须显式指定并解析确认 SHA-384 KDF，再验证互操作性。现有成功记录不能作为目标参数验收证据。

已移除设备标识、证书身份、指纹、主机与账户、部署路径、具体版本和原始日志。

## 集成边界

需分别证明标准 CMS 互操作、仅传封装信息的远程解封、9D 冷启动和 9C 共卡调度。OpenPGP 的无终端失败不能推断 PIV 的行为。已观察到读卡器竞争，不能依赖会话缓存。