SELECT
    a.Name,
    a.Id,
    a.CreatedDate
FROM staging_account a
WHERE a.Id NOT LIKE '001CIE0000%'
  AND a.Name NOT LIKE '%SAMPLE%'
  AND a.Name NOT LIKE '%test%'
  AND a.Name NOT LIKE '%inacti%'
  AND a.CreatedDate >= '2023-09-01T07:16:31.000+0000'
  AND a.Decede__pc = '0'
  AND a.Statut_du_Compte__c IN (
      'Actif',
      'Ne_pas_contacter',
      'À l''étranger',
      'En négociation'
  )

	AND NOT EXISTS (
		SELECT 1
		FROM staging_contract c
		WHERE c.Account__c = a.Id
	)
	AND NOT EXISTS (
		SELECT 1
		FROM staging_accountpartner ap
		JOIN staging_contract c
			ON c.Account__c = ap.Secondary_Account__c
		WHERE ap.Primary_Account__c = a.Id
	  )
	AND NOT EXISTS (
		SELECT 1
		FROM staging_accountpartner ap
		JOIN staging_contract c
			ON c.Account__c = ap.Primary_Account__c
		WHERE ap.Secondary_Account__c = a.Id
	  )