// SPDX-License-Identifier: GPL-2.0-only
/*
 * Minimal, conservative driver for the Summit Microelectronics SMB350
 * charger IC (read-only telemetry + enable/suspend GPIO control).
 *
 * Never touches FLOAT_VOLTAGE (0x03), NVM or charge-current limits.
 */
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/power_supply.h>

#define SMB350_REG_IRQ_STATUS_F	0x3a
#define SMB350_REG_STATUS_A	0x3b
#define SMB350_REG_STATUS_B	0x3d

#define SMB350_DC_PRESENT	BIT(0)
#define SMB350_CHG_EN		BIT(0)
#define SMB350_CHG_ERR		BIT(6)
#define SMB350_CHG_PHASE	GENMASK(2, 1)

struct smb350_charger {
	struct i2c_client *client;
	struct power_supply *psy;
	struct gpio_desc *stat_gpiod;
	struct gpio_desc *en_gpiod;
	struct gpio_desc *susp_gpiod;
};

/* filled per-instance below to avoid non-constant initializer issues */
static char *smb350_supplied_to[] = { "battery", "sbs-1-000b", NULL };

static int smb350_get_status(struct smb350_charger *ch, int *online, int *status_b)
{
	int ret;

	ret = i2c_smbus_read_byte_data(ch->client, SMB350_REG_IRQ_STATUS_F);
	if (ret < 0)
		return ret;
	*online = !!(ret & SMB350_DC_PRESENT);

	ret = i2c_smbus_read_byte_data(ch->client, SMB350_REG_STATUS_B);
	if (ret < 0)
		return ret;
	*status_b = ret;
	return 0;
}

static int smb350_get_property(struct power_supply *psy,
			       enum power_supply_property psp,
			       union power_supply_propval *val)
{
	struct smb350_charger *ch = power_supply_get_drvdata(psy);
	int online, st_b, ret;

	switch (psp) {
	case POWER_SUPPLY_PROP_ONLINE:
	case POWER_SUPPLY_PROP_PRESENT:
		ret = smb350_get_status(ch, &online, &st_b);
		if (ret < 0)
			return -EIO;
		val->intval = online;
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		ret = smb350_get_status(ch, &online, &st_b);
		if (ret < 0)
			return -EIO;
		if (!online) {
			val->intval = POWER_SUPPLY_STATUS_DISCHARGING;
			return 0;
		}
		if (st_b & SMB350_CHG_ERR) {
			val->intval = POWER_SUPPLY_STATUS_NOT_CHARGING;
			return 0;
		}
		/*
		 * STATUS_B bits[2:1]: 0 = no charge / terminated, 1 = pre-charge,
		 * 2 = fast charge, 3 = taper charge.  GPIO STAT low also means
		 * actively charging when wired.
		 */
		if ((ch->stat_gpiod && gpiod_get_value_cansleep(ch->stat_gpiod) == 1) ||
		    ((st_b & SMB350_CHG_EN) && (st_b & SMB350_CHG_PHASE)))
			val->intval = POWER_SUPPLY_STATUS_CHARGING;
		else
			val->intval = POWER_SUPPLY_STATUS_FULL;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_TYPE:
		ret = smb350_get_status(ch, &online, &st_b);
		if (ret < 0)
			return -EIO;
		if (!online || !(st_b & SMB350_CHG_EN) || (st_b & SMB350_CHG_ERR)) {
			val->intval = POWER_SUPPLY_CHARGE_TYPE_NONE;
			return 0;
		}
		if (((st_b & SMB350_CHG_PHASE) >> 1) == 1)
			val->intval = POWER_SUPPLY_CHARGE_TYPE_TRICKLE;
		else
			val->intval = POWER_SUPPLY_CHARGE_TYPE_FAST;
		return 0;
	case POWER_SUPPLY_PROP_HEALTH:
		val->intval = POWER_SUPPLY_HEALTH_GOOD;
		return 0;
	case POWER_SUPPLY_PROP_MODEL_NAME:
		val->strval = "smb350";
		return 0;
	case POWER_SUPPLY_PROP_MANUFACTURER:
		val->strval = "Summit Microelectronics";
		return 0;
	default:
		return -EINVAL;
	}
}

static enum power_supply_property smb350_properties[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_HEALTH,
	POWER_SUPPLY_PROP_MODEL_NAME,
	POWER_SUPPLY_PROP_MANUFACTURER,
};

static int smb350_probe(struct i2c_client *client)
{
	struct smb350_charger *ch;
	struct power_supply_config cfg = {};
	struct power_supply_desc *desc;
	int online, st_b;

	ch = devm_kzalloc(&client->dev, sizeof(*ch), GFP_KERNEL);
	if (!ch)
		return -ENOMEM;

	ch->client = client;
	ch->stat_gpiod = devm_gpiod_get_optional(&client->dev, "stat", GPIOD_IN);
	if (IS_ERR(ch->stat_gpiod))
		return dev_err_probe(&client->dev, PTR_ERR(ch->stat_gpiod), "stat gpio\n");

	ch->susp_gpiod = devm_gpiod_get_optional(&client->dev, "chg-susp", GPIOD_OUT_LOW);
	if (IS_ERR(ch->susp_gpiod))
		return dev_err_probe(&client->dev, PTR_ERR(ch->susp_gpiod), "chg-susp gpio\n");
	/* Release suspend (susp is active-low when asserted): logical 0 = deasserted. */
	if (ch->susp_gpiod)
		gpiod_set_value_cansleep(ch->susp_gpiod, 0);

	ch->en_gpiod = devm_gpiod_get_optional(&client->dev, "chg-en", GPIOD_OUT_HIGH);
	if (IS_ERR(ch->en_gpiod))
		return dev_err_probe(&client->dev, PTR_ERR(ch->en_gpiod), "chg-en gpio\n");
	/* Enable charger (active-low): logical 1 = asserted (pin pulled low). */
	if (ch->en_gpiod)
		gpiod_set_value_cansleep(ch->en_gpiod, 1);

	if (smb350_get_status(ch, &online, &st_b) < 0)
		dev_warn(&client->dev, "SMB350 not responding during probe, registering anyway\n");
	else
		dev_info(&client->dev, "SMB350 online=%d status_b=0x%02x\n", online, st_b);

	desc = devm_kzalloc(&client->dev, sizeof(*desc), GFP_KERNEL);
	if (!desc)
		return -ENOMEM;
	desc->name = dev_name(&client->dev);
	desc->type = POWER_SUPPLY_TYPE_MAINS;
	desc->properties = smb350_properties;
	desc->num_properties = ARRAY_SIZE(smb350_properties);
	desc->get_property = smb350_get_property;
	cfg.supplied_to = (char **)smb350_supplied_to;
	cfg.num_supplicants = 2;
	cfg.drv_data = ch;
	ch->psy = devm_power_supply_register(&client->dev, desc, &cfg);
	if (IS_ERR(ch->psy))
		return PTR_ERR(ch->psy);

	i2c_set_clientdata(client, ch);
	return 0;
}

static const struct of_device_id smb350_of_match[] = {
	{ .compatible = "summit,smb350-charger" },
	{ }
};
MODULE_DEVICE_TABLE(of, smb350_of_match);

static const struct i2c_device_id smb350_id[] = {
	{ "smb350", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, smb350_id);

static struct i2c_driver smb350_driver = {
	.probe = smb350_probe,
	.id_table = smb350_id,
	.driver = {
		.name = "smb350-charger",
		.of_match_table = smb350_of_match,
	},
};
module_i2c_driver(smb350_driver);

MODULE_DESCRIPTION("Minimal Summit SMB350 charger driver");
MODULE_LICENSE("GPL");
