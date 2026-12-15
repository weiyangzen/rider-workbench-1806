import React, { useCallback, useEffect, useState } from "react";
import {
  Button,
  Card,
  ConfigProvider,
  Descriptions,
  Drawer,
  Input,
  Layout,
  Menu,
  Modal,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import zhCN from "antd/locale/zh_CN";

const { Sider, Content } = Layout;

interface CandidateItem {
  candidate_id: string;
  name_masked: string;
  phone_masked: string;
  phone_token: string;
  city: string;
  district: string;
  source_channel: string;
  status: string;
  assigned_recruiter: string;
  reject_reason: string | null;
  created_at: string;
}

interface StationItem {
  station_id: string;
  name: string;
  city: string;
  district: string;
  open_quota: number;
  interview_slots: string[];
}

interface BookingItem {
  booking_id: string;
  candidate_id: string;
  station_id: string;
  station_name: string;
  slot_time: string;
  status: string;
}

interface OutboxItem {
  event_id: string;
  event_type: string;
  idempotency_key: string;
  signature_hex: string;
  status: string;
  created_at: string;
}

const STATUS_META: Record<string, { label: string; color: string }> = {
  new: { label: "新线索", color: "default" },
  collecting: { label: "信息收集中", color: "processing" },
  complete: { label: "资料齐备", color: "cyan" },
  booked: { label: "已约面试", color: "blue" },
  interviewed: { label: "已面试", color: "geekblue" },
  hired: { label: "已入职", color: "green" },
  rejected: { label: "不合适", color: "red" },
  handoff: { label: "人工跟进", color: "orange" },
};

const ANTD_THEME = {
  token: {
    colorPrimary: "#0f766e",
    colorInfo: "#0f766e",
    colorBgLayout: "#f8fafc",
    colorBgContainer: "#ffffff",
    colorBorderSecondary: "#e2e8f0",
    borderRadius: 6,
    fontSize: 13,
  },
  components: {
    Table: {
      cellPaddingBlockSM: 8,
      headerBg: "#f8fafc",
      headerColor: "#475569",
    },
  },
};

export function App(): React.ReactElement {
  const [token, setToken] = useState<string>("");
  const [watermarkText, setWatermarkText] = useState<string>("张明 · EMP102 · 2026-12-15");
  const [navKey, setNavKey] = useState<string>("candidates");

  const initParams = new URLSearchParams(window.location.search);
  const [cityFilter, setCityFilter] = useState<string>(initParams.get("city") || "");
  const [statusFilter, setStatusFilter] = useState<string>(initParams.get("status") || "");
  const [searchQ, setSearchQ] = useState<string>(initParams.get("q") || "");

  const [candidates, setCandidates] = useState<CandidateItem[]>([]);
  const [stations, setStations] = useState<StationItem[]>([]);
  const [bookings, setBookings] = useState<BookingItem[]>([]);
  const [outbox, setOutbox] = useState<OutboxItem[]>([]);
  const [loading, setLoading] = useState<boolean>(false);

  const [activeCandidate, setActiveCandidate] = useState<CandidateItem | null>(null);

  // Ephemeral plaintext reveal modal state (strictly React local state, NEVER localStorage/sessionStorage!)
  const [revealOpen, setRevealOpen] = useState<boolean>(false);
  const [revealReason, setRevealReason] = useState<string>("");
  const [ephemeralPhone, setEphemeralPhone] = useState<string | null>(null);
  const [ephemeralAuditId, setEphemeralAuditId] = useState<string>("");

  // Mandatory-reason reject modal state
  const [rejectOpen, setRejectOpen] = useState<boolean>(false);
  const [rejectReason, setRejectReason] = useState<string>("");

  // Atomic booking modal state
  const [bookOpen, setBookOpen] = useState<boolean>(false);
  const [bookStationId, setBookStationId] = useState<string>("st_sh_pd_01");
  const [bookSlot, setBookSlot] = useState<string>("2026-12-16 10:00");

  const syncUrlParams = useCallback((city: string, st: string, q: string) => {
    const next = new URLSearchParams();
    if (city) next.set("city", city);
    if (st) next.set("status", st);
    if (q) next.set("q", q);
    const qs = next.toString();
    window.history.replaceState(null, "", qs ? `?${qs}` : window.location.pathname);
  }, []);

  const authFetch = useCallback(
    async <T,>(url: string, init?: RequestInit): Promise<T> => {
      const resp = await fetch(url, {
        ...init,
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
          ...(init?.headers || {}),
        },
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err?.detail?.message || `HTTP ${resp.status}`);
      }
      return (await resp.json()) as T;
    },
    [token]
  );

  useEffect(() => {
    fetch("/api/v1/auth/demo-token", { method: "POST" })
      .then((r) => r.json())
      .then((d: { access_token: string; staff: { watermark: string } }) => {
        setToken(d.access_token);
        if (d.staff?.watermark) setWatermarkText(d.staff.watermark);
      })
      .catch(() => message.error("工作台认证初始化失败"));
  }, []);

  const reloadAll = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (cityFilter) qs.set("city", cityFilter);
      if (statusFilter) qs.set("status", statusFilter);
      if (searchQ) qs.set("q", searchQ);
      const [cData, sData, bData, oData] = await Promise.all([
        authFetch<{ items: CandidateItem[] }>(`/api/v1/candidates?${qs.toString()}`),
        authFetch<{ stations: StationItem[] }>("/api/v1/stations"),
        authFetch<{ bookings: BookingItem[] }>("/api/v1/bookings"),
        authFetch<{ events: OutboxItem[] }>("/api/v1/outbox"),
      ]);
      setCandidates(cData.items);
      setStations(sData.stations);
      setBookings(bData.bookings);
      setOutbox(oData.events);
    } finally {
      setLoading(false);
    }
  }, [authFetch, cityFilter, searchQ, statusFilter, token]);

  useEffect(() => {
    reloadAll();
  }, [reloadAll]);

  const handleCloseReveal = () => {
    setRevealOpen(false);
    setEphemeralPhone(null);
    setEphemeralAuditId("");
    setRevealReason("");
  };

  const handleConfirmReveal = async () => {
    if (!activeCandidate) return;
    if (revealReason.trim().length < 4) {
      message.warning("请填写不少于 4 字的解敏业务理由");
      return;
    }
    try {
      const res = await authFetch<{ plaintext_phone: string; audit_id: string }>(
        `/api/v1/candidates/${activeCandidate.candidate_id}/detokenize-phone`,
        { method: "POST", body: JSON.stringify({ reason: revealReason.trim() }) }
      );
      setEphemeralPhone(res.plaintext_phone);
      setEphemeralAuditId(res.audit_id);
    } catch (err) {
      message.error(String(err));
    }
  };

  const handleConfirmReject = async () => {
    if (!activeCandidate) return;
    if (rejectReason.trim().length < 4) {
      message.warning("标记不合适必须填写不少于 4 字的原因");
      return;
    }
    try {
      await authFetch(`/api/v1/candidates/${activeCandidate.candidate_id}/transition`, {
        method: "POST",
        body: JSON.stringify({ target_status: "rejected", reject_reason: rejectReason.trim() }),
      });
      message.success("已更新候选人状态并写入 Outbox 事件");
      setRejectOpen(false);
      setRejectReason("");
      setActiveCandidate(null);
      reloadAll();
    } catch (err) {
      message.error(String(err));
    }
  };

  const handleConfirmBooking = async () => {
    if (!activeCandidate) return;
    try {
      await authFetch("/api/v1/bookings", {
        method: "POST",
        body: JSON.stringify({
          candidate_id: activeCandidate.candidate_id,
          station_id: bookStationId,
          slot_time: bookSlot,
        }),
      });
      message.success("面试预约已锁定名额");
      setBookOpen(false);
      setActiveCandidate(null);
      reloadAll();
    } catch (err) {
      message.error(String(err));
    }
  };

  const columns: ColumnsType<CandidateItem> = [
    { title: "候选人", dataIndex: "name_masked", width: 100 },
    {
      title: "手机号（默认掩码）",
      dataIndex: "phone_masked",
      width: 145,
      render: (v: string) => <span className="wb-tabular">{v}</span>,
    },
    { title: "城市", dataIndex: "city", width: 95 },
    { title: "区域", dataIndex: "district", width: 110 },
    { title: "来源渠道", dataIndex: "source_channel", width: 120 },
    {
      title: "状态",
      dataIndex: "status",
      width: 105,
      render: (st: string) => {
        const meta = STATUS_META[st] || { label: st, color: "default" };
        return <Tag color={meta.color}>{meta.label}</Tag>;
      },
    },
    { title: "跟进专员", dataIndex: "assigned_recruiter", width: 110 },
    {
      title: "操作",
      key: "actions",
      width: 110,
      render: (_: unknown, row: CandidateItem) => (
        <Button size="small" type="link" onClick={() => setActiveCandidate(row)} data-testid={`btn-detail-${row.candidate_id}`}>
          详情跟进
        </Button>
      ),
    },
  ];

  const totalQuota = stations.reduce((acc, s) => acc + s.open_quota, 0);

  return (
    <ConfigProvider locale={zhCN} theme={ANTD_THEME}>
      {/* Personal anti-screenshot watermark overlay (AC 6) */}
      <div className="wb-watermark" aria-hidden="true" data-testid="personal-watermark">
        {Array.from({ length: 16 }).map((_, idx) => (
          <span key={idx}>{watermarkText}</span>
        ))}
      </div>

      <Layout style={{ minHeight: "100vh" }}>
        <header className="wb-topbar">
          <span className="wb-brand">骑手招聘工作台</span>
          <Space size="middle">
            <Tag color="teal">上海 / 杭州</Tag>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {watermarkText}
            </Typography.Text>
          </Space>
        </header>

        <Layout>
          <Sider width={196} theme="light" style={{ borderRight: "1px solid #e2e8f0" }}>
            <Menu
              mode="inline"
              selectedKeys={[navKey]}
              onClick={(e) => setNavKey(e.key)}
              style={{ borderInlineEnd: 0, paddingTop: 8 }}
              items={[
                { key: "candidates", label: "线索与候选人池" },
                { key: "schedule", label: "面试日程" },
                { key: "stations", label: "站点名额" },
                { key: "outbox", label: "Webhook 事件队列" },
              ]}
            />
          </Sider>

          <Content style={{ padding: 20 }}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 12, marginBottom: 16 }}>
              <Card size="small">
                <Statistic title="候选人总数" value={candidates.length} />
              </Card>
              <Card size="small">
                <Statistic title="已约面试" value={bookings.length} />
              </Card>
              <Card size="small">
                <Statistic title="站点剩余名额" value={totalQuota} />
              </Card>
              <Card size="small">
                <Statistic title="已签发 Outbox 事件" value={outbox.length} />
              </Card>
            </div>

            {navKey === "candidates" && (
              <Card
                size="small"
                title="候选人跟进列表"
                extra={
                  <Space wrap>
                    <Select
                      size="small"
                      style={{ width: 115 }}
                      placeholder="城市"
                      allowClear
                      value={cityFilter || undefined}
                      onChange={(v) => {
                        const nv = v || "";
                        setCityFilter(nv);
                        syncUrlParams(nv, statusFilter, searchQ);
                      }}
                      options={[
                        { value: "shanghai", label: "上海" },
                        { value: "hangzhou", label: "杭州" },
                      ]}
                    />
                    <Select
                      size="small"
                      style={{ width: 120 }}
                      placeholder="状态"
                      allowClear
                      value={statusFilter || undefined}
                      onChange={(v) => {
                        const nv = v || "";
                        setStatusFilter(nv);
                        syncUrlParams(cityFilter, nv, searchQ);
                      }}
                      options={Object.entries(STATUS_META).map(([k, v]) => ({ value: k, label: v.label }))}
                    />
                    <Input.Search
                      size="small"
                      style={{ width: 180 }}
                      placeholder="搜索区域 / 渠道"
                      value={searchQ}
                      onChange={(e) => {
                        setSearchQ(e.target.value);
                        syncUrlParams(cityFilter, statusFilter, e.target.value);
                      }}
                    />
                  </Space>
                }
              >
                <Table
                  rowKey="candidate_id"
                  size="small"
                  loading={loading}
                  columns={columns}
                  dataSource={candidates}
                  pagination={{ pageSize: 10 }}
                />
              </Card>
            )}

            {navKey === "schedule" && (
              <Card size="small" title="面试日程（日 / 周视图）">
                <Table
                  rowKey="booking_id"
                  size="small"
                  dataSource={bookings}
                  columns={[
                    { title: "预约号", dataIndex: "booking_id" },
                    { title: "候选人 ID", dataIndex: "candidate_id" },
                    { title: "站点", dataIndex: "station_name" },
                    { title: "时段", dataIndex: "slot_time" },
                    { title: "状态", dataIndex: "status", render: (v: string) => <Tag color="blue">{v}</Tag> },
                  ]}
                />
              </Card>
            )}

            {navKey === "stations" && (
              <Card size="small" title="站点并发锁定名额">
                <Table
                  rowKey="station_id"
                  size="small"
                  dataSource={stations}
                  columns={[
                    { title: "站点编码", dataIndex: "station_id" },
                    { title: "站点名称", dataIndex: "name" },
                    { title: "城市", dataIndex: "city" },
                    { title: "区域", dataIndex: "district" },
                    {
                      title: "剩余名额",
                      dataIndex: "open_quota",
                      render: (v: number) => <Tag color={v > 0 ? "green" : "red"}>{v}</Tag>,
                    },
                  ]}
                />
              </Card>
            )}

            {navKey === "outbox" && (
              <Card size="small" title="Outbox HMAC-SHA256 幂等事件队列">
                <Table
                  rowKey="event_id"
                  size="small"
                  dataSource={outbox}
                  columns={[
                    { title: "事件 ID", dataIndex: "event_id" },
                    { title: "事件类型", dataIndex: "event_type" },
                    { title: "幂等键", dataIndex: "idempotency_key" },
                    {
                      title: "HMAC 摘要",
                      dataIndex: "signature_hex",
                      render: (v: string) => <code>{v.slice(0, 16)}...</code>,
                    },
                    { title: "状态", dataIndex: "status", render: (v: string) => <Tag color="green">{v}</Tag> },
                  ]}
                />
              </Card>
            )}
          </Content>
        </Layout>

        {/* Non-occluding right slide-in Drawer (Polaris detail pattern) */}
        <Drawer
          title={activeCandidate ? `候选人详情 · ${activeCandidate.name_masked}` : "候选人详情"}
          width={420}
          open={Boolean(activeCandidate)}
          onClose={() => setActiveCandidate(null)}
        >
          {activeCandidate && (
            <Space direction="vertical" style={{ width: "100%" }} size="middle">
              <Descriptions column={1} size="small" bordered>
                <Descriptions.Item label="候选人编号">{activeCandidate.candidate_id}</Descriptions.Item>
                <Descriptions.Item label="掩码手机号">{activeCandidate.phone_masked}</Descriptions.Item>
                <Descriptions.Item label="城市 / 区域">
                  {activeCandidate.city} · {activeCandidate.district}
                </Descriptions.Item>
                <Descriptions.Item label="渠道">{activeCandidate.source_channel}</Descriptions.Item>
                <Descriptions.Item label="当前状态">
                  <Tag color={STATUS_META[activeCandidate.status]?.color || "default"}>
                    {STATUS_META[activeCandidate.status]?.label || activeCandidate.status}
                  </Tag>
                </Descriptions.Item>
                {activeCandidate.reject_reason && (
                  <Descriptions.Item label="不合适原因">{activeCandidate.reject_reason}</Descriptions.Item>
                )}
              </Descriptions>

              <Space wrap>
                <Button type="primary" onClick={() => setRevealOpen(true)} data-testid="btn-open-detokenize">
                  查看完整手机号
                </Button>
                <Button onClick={() => setBookOpen(true)} data-testid="btn-open-book">
                  安排站点面试
                </Button>
                <Button danger onClick={() => setRejectOpen(true)} data-testid="btn-open-reject">
                  标记不合适
                </Button>
              </Space>
            </Space>
          )}
        </Drawer>

        {/* Ephemeral single-view detokenize modal (zero frontend cache) */}
        <Modal
          title="申请临时查看完整手机号"
          open={revealOpen}
          onCancel={handleCloseReveal}
          footer={
            ephemeralPhone
              ? [
                  <Button key="close" type="primary" onClick={handleCloseReveal} data-testid="btn-close-detokenize">
                    拨打完成并立即清除
                  </Button>,
                ]
              : [
                  <Button key="cancel" onClick={handleCloseReveal}>
                    取消
                  </Button>,
                  <Button key="ok" type="primary" onClick={handleConfirmReveal} data-testid="btn-submit-detokenize">
                    提交理由并解敏
                  </Button>,
                ]
          }
        >
          {!ephemeralPhone ? (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Typography.Text type="secondary">
                调用安全保险箱解敏将全程写入哈希链审计日志，明文仅本次弹窗可见、关闭即销毁。
              </Typography.Text>
              <Input
                placeholder="请输入业务理由（至少 4 字，如：电话确认面试时间）"
                value={revealReason}
                onChange={(e) => setRevealReason(e.target.value)}
                data-testid="input-detokenize-reason"
              />
            </Space>
          ) : (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Typography.Title level={3} style={{ margin: 0 }} data-testid="plaintext-phone-value">
                {ephemeralPhone}
              </Typography.Title>
              <Typography.Text type="secondary">审计流水号：{ephemeralAuditId}（未写入浏览器本地存储）</Typography.Text>
            </Space>
          )}
        </Modal>

        {/* Mandatory-reason reject modal */}
        <Modal
          title="标记候选人不合适"
          open={rejectOpen}
          onCancel={() => {
            setRejectOpen(false);
            setRejectReason("");
          }}
          footer={[
            <Button
              key="cancel"
              onClick={() => {
                setRejectOpen(false);
                setRejectReason("");
              }}
            >
              取消
            </Button>,
            <Button key="ok" danger type="primary" onClick={handleConfirmReject} data-testid="btn-submit-reject">
              确认标记
            </Button>,
          ]}
        >
          <Input.TextArea
            rows={3}
            placeholder="必填：请输入明确不合适原因（至少 4 字）"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            data-testid="input-reject-reason"
          />
        </Modal>

        {/* Atomic station booking modal */}
        <Modal
          title="安排站点面试（原子锁名额）"
          open={bookOpen}
          onCancel={() => setBookOpen(false)}
          onOk={handleConfirmBooking}
          okText="确认预约"
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Select
              style={{ width: "100%" }}
              value={bookStationId}
              onChange={(v) => setBookStationId(v)}
              options={stations.map((s) => ({
                value: s.station_id,
                label: `${s.name}（余位 ${s.open_quota}）`,
              }))}
            />
            <Input value={bookSlot} onChange={(e) => setBookSlot(e.target.value)} />
          </Space>
        </Modal>
      </Layout>
    </ConfigProvider>
  );
}
